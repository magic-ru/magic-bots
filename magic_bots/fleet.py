"""Пачка ботов: потоки, общий лог, остановка.

Флот поднимает ботов по составам из config.json: сколько ботов и чем заняты.
Аккаунты раздаются составам по порядку из accounts.txt, каждый одному боту:
составов может быть сколько угодно, но на всех делится один список. Заходят
вразнобой - иначе все стучатся в рукопожатие разом и сервер отвечает не всем.

Лог держим здесь же, кольцом на последние строки, с монотонным курсором: панель
читает его с того места, где остановилась в прошлый раз, и ей не нужно ни
подписок, ни постоянного соединения.

Один Squad на весь процесс - живых игроков на арене считают вычитанием своих
заявок, и делить этот счёт между составами нельзя. Party там же и по той же
причине: в подземелье ходят группой, и собирается она из всех, кто свободен, а не
из одного состава.
"""
import threading
import time
from collections import deque

from magic_bots import accounts, activities
from magic_bots.activities.party import Party
from magic_bots.activities.squad import Squad
from magic_bots.bot import Bot
from magic_bots.human import Human

LOG_LINES = 500
START_PAUSE = 1.5     # пауза между входами
STOP_WAIT = 20.0      # сколько ждать, пока боты сами закончат


class Log:
    """Кольцо строк с курсором: панель читает с того места, где встала."""

    def __init__(self, size=LOG_LINES):
        self.lock = threading.Lock()
        self.lines = deque(maxlen=size)
        self.first = 0     # номер самой старой целой строки
        self.next = 0      # номер, который получит следующая

    def add(self, login, name, message):
        with self.lock:
            if len(self.lines) == self.lines.maxlen:
                self.first += 1     # самую старую вытеснили
            self.lines.append({"at": time.strftime("%H:%M:%S"), "login": login,
                               "name": name, "text": message})
            self.next += 1

    def since(self, cursor):
        """(следующий курсор, строки начиная с cursor)."""
        with self.lock:
            start = min(max(int(cursor or 0), self.first), self.next)
            return self.next, list(self.lines)[start - self.first:]


class Fleet:
    def __init__(self, config=None, log=None):
        self.config = dict(config or {})
        self.log = log or Log()
        self.plan = []            # [(бот, сколько минут работать)]
        self.threads = []
        self.launcher = None
        self.crew = {}            # логин -> его поток: чтобы поднять или убрать одного
        self.rejected = set()     # логины, которых сервер не пустил
        self.shared = {}
        self.stop_event = threading.Event()
        self._lock = threading.Lock()

    # ---- состав ------------------------------------------------------------

    def build(self):
        """Боты по составам. Аккаунты раздаются по порядку, без повторов."""
        pairs = accounts.load(self.config.get("accounts") or accounts.ACCOUNTS_FILE)
        skip = set(self.config.get("skip") or ()) | self.rejected
        pairs = [(login, password) for login, password in pairs if login not in skip]
        if not pairs:
            raise RuntimeError("некого выпускать: проверьте accounts.txt")
        if self.rejected:
            self.log.add("", "флот", "мимо %d аккаунтов, которых не пускают: %s"
                         % (len(self.rejected), ", ".join(sorted(self.rejected))))

        game = self.config.get("game") or {}
        manners = Human(self.config.get("humanize"))
        default_minutes = int(self.config.get("minutes") or 0)
        squads = self.config.get("squads") or []
        if not squads:
            raise RuntimeError("в config.json нет ни одного состава")

        # rejected тот же объект от пуска к пуску: кого не пустили однажды, того
        # больше не выпускаем, и место в составе достаётся следующему по списку
        self.shared = {"squad": Squad(), "party": Party(), "rejected": self.rejected}
        plan, taken = [], 0
        for number, squad in enumerate(squads, 1):
            # аккаунт достаётся одному боту: составы разбирают список по очереди,
            # и последним может не хватить - о чём и говорим вслух
            title = str(squad.get("name") or "").strip() or "состав %d" % number
            count = int(squad.get("count") or 0)
            share = pairs[taken:taken + count]
            taken += len(share)
            if len(share) < count:
                self.log.add("", "флот", "«%s»: не хватило аккаунтов, просили %d, дали %d"
                             % (title, count, len(share)))
            if not share:
                continue
            minutes = int(squad.get("minutes", default_minutes) or 0)
            for login, password in share:
                acts = activities.build(squad.get("do"))
                bot = Bot(login, password, acts, game=game, shared=self.shared,
                          note=self.log.add, stop=self.stop_event, squad=title,
                          squad_at=number - 1, human=manners)
                plan.append((bot, minutes))
            self.log.add("", "флот", "«%s»: %d ботов, занятия - %s"
                         % (title, len(share), activities.names(acts)))
        if not plan:
            raise RuntimeError("составы есть, а ботов не набралось")
        return plan

    # ---- пуск и остановка --------------------------------------------------

    def running(self):
        if self.launcher and self.launcher.is_alive():
            return True
        return any(thread.is_alive() for thread in self.threads)

    def start(self):
        with self._lock:
            if self.running():
                return False
            self.plan = self.build()
            self.stop_event = threading.Event()
            for bot, _ in self.plan:
                bot.stop = self.stop_event
            self.threads = []
            self.crew = {}
            launcher = threading.Thread(target=self.launch, args=(self.config,),
                                        daemon=True, name="launcher")
            launcher.start()
            self.launcher = launcher
            return True

    def launch(self, config):
        pause = config.get("start_pause")
        pause = START_PAUSE if pause in (None, "") else float(pause)
        manners = Human(config.get("humanize"))
        for bot, minutes in self.plan:
            with self._lock:
                if self.stop_event.is_set():
                    return
                if bot.login in self.crew or bot.halt.is_set():
                    continue
                self.raise_bot(bot, minutes)
            # вход вразнобой: ровный шаг между входами виден со стороны не хуже,
            # чем толпа, влетевшая в игру разом. Заодно пауза прерываемая - «Стоп»
            # не будет её дожидаться
            delay = min(pause + manners.pause("enter"), threading.TIMEOUT_MAX)
            self.stop_event.wait(delay)

    def raise_bot(self, bot, minutes):
        """Поднять одного бота в своём потоке."""
        bot.halt.clear()
        thread = threading.Thread(target=bot.run, args=(minutes,), daemon=True,
                                  name=bot.login)
        thread.start()
        self.threads.append(thread)
        self.crew[bot.login] = thread
        return thread

    def rename(self):
        """Составы переименовали в панели - боты должны знать новое имя.

        Имя достаётся боту при пуске, а правят его на ходу, поэтому после каждого
        сохранения настроек разносим имена заново - иначе в таблице висело бы
        прежнее до следующего пуска.
        """
        squads = self.config.get("squads") or []
        for bot, _ in self.plan:
            if bot.squad_at >= len(squads):
                continue
            title = str(squads[bot.squad_at].get("name") or "").strip()
            bot.squad = title or "состав %d" % (bot.squad_at + 1)

    # ---- по одному ---------------------------------------------------------

    def find(self, login):
        """Бот и его срок по логину."""
        for bot, minutes in self.plan:
            if bot.login == login:
                return bot, minutes
        return None, 0

    def alive(self, login):
        thread = self.crew.get(login)
        return bool(thread and thread.is_alive())

    def halt_bot(self, login):
        """Убрать из игры одного бота, не трогая остальных."""
        with self._lock:
            bot, _ = self.find(login)
            if not bot:
                return False, "такого бота в составах нет"
            queued = (login not in self.crew and self.launcher and self.launcher.is_alive()
                      and not self.stop_event.is_set() and not bot.halt.is_set())
            if not (queued or self.alive(login)):
                return False, "он и так не в игре"
            bot.halt.set()
            self.log.add("", "флот", "«%s» отправлен на выход" % (bot.name or login))
            return True, "останавливаю «%s»" % (bot.name or login)

    def wake_bot(self, login):
        """Вернуть в игру бота, которого убрали или который сам сошёл."""
        with self._lock:
            bot, minutes = self.find(login)
            if not bot:
                return False, "такого бота в составах нет"
            if self.stop_event.is_set():
                return False, "флот остановлен: нажмите «Пуск»"
            if self.alive(login):
                return False, "он уже в игре"
            if login in self.crew:
                bot.forget()
                bot.close()
            self.raise_bot(bot, minutes)
            self.log.add("", "флот", "«%s» заходит заново" % (bot.name or login))
            return True, "поднимаю «%s»" % (bot.name or login)

    def stop(self, timeout=STOP_WAIT, *, background=False):
        """Остановить текущий запуск. В фоне возвращает, начата ли остановка."""
        with self._lock:
            if background and (self.stop_event.is_set() or not self.running()):
                return False
            self.stop_event.set()
            threads = ([self.launcher] if self.launcher else []) + self.threads
            plan = self.plan
        if background:
            threading.Thread(target=self._finish_stop, args=(threads, plan, timeout),
                             daemon=True, name="stopper").start()
            return True
        return self._finish_stop(threads, plan, timeout)

    def _finish_stop(self, threads, plan, timeout):
        deadline = time.monotonic() + timeout
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        for bot, _ in plan:
            bot.close()
        running = any(thread.is_alive() for thread in threads)
        if running:
            self.log.add("", "флот", "кто-то не закончил за %d сек, брошен" % timeout)
        return not running

    def wait(self):
        """Дождаться конца работы. Ctrl-C останавливает по-хорошему."""
        try:
            while self.running():
                time.sleep(0.5)
        except KeyboardInterrupt:
            print("останавливаю ботов")
            self.stop()

    # ---- для панели --------------------------------------------------------

    def state(self):
        with self._lock:
            plan = self.plan
            running = self.running()
            alive = {login for login, thread in self.crew.items() if thread.is_alive()}
        bots = []
        for bot, _ in plan:
            one = bot.state()
            one["alive"] = bot.login in alive
            bots.append(one)
        return {"running": running, "bots": bots}
