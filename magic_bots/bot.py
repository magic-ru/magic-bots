"""Бот: один цикл на все занятия.

Занятия объявляют, когда им можно и как часто (magic_bots/activities/base.py), а цикл
раздаёт им управление: сперва срочное - наш ход в бою, - потом то, чему пора.
Пакеты качаются в этом же цикле, поэтому состояние всегда свежее.

Друг о друге занятия не знают, договариваются через поля бота:

    claim     подана заявка на арену: из мировой драки бой постарается выйти
    summoned  позвали на арену: идёт перенос, расстановка или сам бой арены
    waiting   долгих дел не начинать, вот-вот перенесёт

Ещё бот держит комнату, говорит в лог и поднимается заново, когда рвётся связь.
"""
import threading
import time

from magic_bots.client import Client, ServerError
from magic_bots.human import Human
from magic_bots.world import Field

RETRY_PAUSE = 5.0
MAX_RETRY_PAUSE = 60.0
STABLE_SESSION = 30.0
MAX_FAILS = 5


class Bot:
    def __init__(self, login, password, activities, game=None, shared=None,
                 note=None, stop=None, squad="", squad_at=0, human=None):
        self.login = login
        self.password = password
        self.activities = activities
        self.game = game or {}
        self.human = human or Human()   # как медлить и говорить: повадки на весь флот
        self.shared = shared or {}      # что боты делят: арены и заявки
        self.note = note                # куда писать лог, кроме консоли
        self.stop = stop                # threading.Event: панель просит остановиться
        self.squad = squad              # из какого состава: так его видно в панели
        self.squad_at = squad_at        # его номер в настройках: имя правят на ходу
        self.halt = threading.Event()   # личная остановка: панель убирает одного бота
        self.underground = False        # в подземелье: по «чем занят» этого не понять

        self.client = None
        self._run_deadline = float("inf")
        self._started = []
        self.name = login
        self.field = Field()
        self.room_id = None
        self.room_name = ""

        self.doing = "не в игре"        # чем занят - это видно в панели
        self.claim = None
        self.summoned = None
        self.waiting = None

    # ---- лог ---------------------------------------------------------------

    def say(self, message):
        print("[%-16s] %s" % (self.name, message), flush=True)
        if self.note:
            self.note(self.login, self.name, message)

    # ---- время -------------------------------------------------------------

    def pump(self, seconds=0.5):
        self.client.pump(seconds)

    def until(self, done, seconds):
        """Дождаться события, а не времени: срок здесь потолок, а не пауза.

        Прерывается тем же, чем rest, - боем, своим ходом и остановкой, - но
        сперва смотрит, не случилось ли уже то, чего ждём.
        """
        deadline = min(time.monotonic() + seconds, self._run_deadline)
        while True:
            if done():
                return True
            left = deadline - time.monotonic()
            if self.stopping() or left <= 0:
                return False
            self.client.pump(min(0.2, max(0.05, left)))
            if done():
                return True
            if self.stopping() or self.client.my_turn or self.waiting:
                return False

    def linger(self, kind):
        """Помедлить, как медлил бы человек. Повадки выключены - не медлим вовсе."""
        if not self._can_continue():
            return False
        wait = self.human.pause(kind)
        if wait <= 0:
            self.client.pump(0.05)      # пакеты разобрать всё равно надо
            return self._can_continue()
        return self.rest(wait)

    def rest(self, seconds):
        """Пауза, которую прерывает начавшийся бой или остановка.

        Пакеты при этом разбираются: без них мы не заметили бы ни своего хода, ни
        переноса на арену. Возвращает, дождались ли конца: False значит «брось,
        что делал, есть дело поважнее».
        """
        deadline = time.monotonic() + seconds
        while self._can_continue():
            now = time.monotonic()
            left = deadline - now
            if left <= 0:
                return True
            left = min(left, self._run_deadline - now)
            self.client.pump(min(0.4, max(0.05, left)))
            if self.stopping() or self.client.fight or self.client.my_turn or self.waiting:
                return False
        return False

    def stopping(self):
        """Пора закончить: остановили весь флот или этого бота отдельно."""
        return bool(self.halt.is_set() or (self.stop and self.stop.is_set()))

    def _can_continue(self):
        return not self.stopping() and time.monotonic() < self._run_deadline

    def _wait_retry(self, seconds):
        wake_at = time.monotonic() + seconds
        while not self.stopping():
            left = wake_at - time.monotonic()
            if left <= 0:
                return
            self.halt.wait(min(left, 0.25))

    # ---- комната -----------------------------------------------------------

    def on_room(self, data):
        if not self._can_continue():
            return
        room = data.get("room") if isinstance(data.get("room"), dict) else data
        if getattr(self.client, "room", room) is not room:
            return
        room_id = room.get("room_id")
        changed = room_id != self.room_id
        self.field = Field.from_room(room)
        self.room_name = room.get("name") or str(room_id or "?")
        self.room_id = room_id
        if changed or self.client.my_cell() is None:
            self.client.refresh_self()
        if changed and self.room_id == room_id:
            self.say("зашёл в «%s», народу %d, я на %s"
                     % (self.room_name, len(self.client.things("person")),
                        self.client.my_cell()))

    # ---- вход --------------------------------------------------------------

    def enter(self):
        if not self._can_continue():
            return
        self.client = Client(self.login, self.password,
                             self.game.get("host"), self.game.get("port"),
                             char_index=int(self.game.get("char") or 0),
                             log=self.say)
        self.client.can_act = self._can_continue
        self.client.on("GETROOM", self.on_room)
        char = self.client.connect()
        if not self._can_continue():
            return
        if "rejected" in self.shared:
            self.shared["rejected"].discard(self.login)
        self.name = char.get("name") or self.login
        # свои узнают друг друга по id: в группе может стоять и живой игрок
        self.shared.setdefault("ours", {})[self.login] = self.client.uid
        self.client.stats = {**(char.get("stats") or {}), **self.client.stats}
        # заходить могли посреди похода: группа, бой и комната остались прежними,
        # но сам сервер о них не напомнит - о составе группы надо спросить
        self.client.ask_group()
        if not self._can_continue():
            return
        if not self.client.ask_room() and self.room_id is None and self._can_continue():
            raise TimeoutError("сервер не прислал комнату при входе")
        for activity in self.activities:
            if not self._can_continue():
                return
            self._started.append(activity)
            activity.start(self)
        self.doing = "вошёл"

    def forget(self):
        """Заход кончился: занятия забывают всё, что накопили."""
        for activity in self._started:
            try:
                activity.reset(self)
            except Exception as exc:
                self.say("«%s» не убралось за собой: %s" % (activity.name, exc))
        self._started.clear()
        self.shared.get("ours", {}).pop(self.login, None)
        self.claim = self.summoned = self.waiting = None
        self.underground = False
        self.room_id = None
        self.room_name = ""
        self.field = Field()

    # ---- основной цикл -----------------------------------------------------

    def run(self, minutes=0):
        # ноль означает «без ограничения»: боты живут, пока их не остановят
        deadline = time.monotonic() + minutes * 60 if minutes else float("inf")
        self._run_deadline = deadline
        fails = 0
        retry_pause = RETRY_PAUSE
        while self._can_continue():
            try:
                self.enter()
                entered = time.monotonic()
                try:
                    self.live(deadline)
                finally:
                    if time.monotonic() - entered >= STABLE_SESSION:
                        fails = 0
                        retry_pause = RETRY_PAUSE
                break
            except ServerError as exc:
                fails += 1
                if exc.hopeless:
                    # такого аккаунта нет, пароль не тот или он забанен: заходить
                    # заново бессмысленно, а место в составе пусть достанется другому
                    self.doing = "не пускают"
                    self.say("аккаунт не пускают: %s" % exc)
                    self.shared.setdefault("rejected", set()).add(self.login)
                    break
                self.say("сервер ответил ошибкой: %s" % exc)
            except OSError as exc:
                self.say("связь оборвалась (%s), захожу заново" % exc)
            except Exception as exc:
                fails += 1
                self.say("сорвалось: %s" % exc)
            finally:
                try:
                    self.forget()
                finally:
                    self.close()
                    self.client = None
            if fails >= MAX_FAILS:
                self.say("%d раз подряд не вышло, больше не пробую" % fails)
                break
            self._wait_retry(min(retry_pause, deadline - time.monotonic()))
            retry_pause = min(retry_pause * 2, MAX_RETRY_PAUSE)
        self._run_deadline = float("inf")
        if self.login not in self.shared.get("rejected", ()):
            self.doing = "не в игре"

    def live(self, deadline):
        due = dict.fromkeys(self.activities, 0.0)
        while not self.stopping() and time.monotonic() < deadline:
            self.client.pump(0.4)
            if self.stopping() or time.monotonic() >= deadline:
                break

            # сперва срочное: свой ход в бою ждать не может
            for activity in self.activities:
                if activity.allowed(self) and activity.urgent(self):
                    self.attempt(activity, due)
                    break
            else:
                now = time.monotonic()
                for activity in self.activities:
                    if activity.allowed(self) and now >= due[activity]:
                        self.attempt(activity, due)
                        break
        self.say("остановлен" if self.stopping() else "время вышло, выхожу")
        for activity in self._started:
            try:
                activity.finish(self)
            except Exception as exc:
                self.say("«%s» не убралось за собой: %s" % (activity.name, exc))

    def attempt(self, activity, due):
        """Дать занятию сделать шаг. Ошибку внутри переживаем, обрыв - нет."""
        try:
            wait = activity.step(self)
        except (ConnectionError, OSError, TimeoutError):
            raise
        except Exception as exc:
            self.say("«%s» не вышло: %s" % (activity.name, exc))
            wait = None
        due[activity] = time.monotonic() + (activity.every if wait is None else float(wait))

    # ---- для панели --------------------------------------------------------

    def state(self):
        client = self.client
        stats = (client.stats if client else None) or {}
        return {
            "login": self.login,
            "name": self.name,
            "squad": self.squad,
            "dungeon": self.underground,
            "level": stats.get("level"),
            "hp": stats.get("hp"),
            "max_hp": stats.get("max_hp"),
            "where": self.room_name,
            "doing": self.doing,
            "claim": self.claim,
            "fight": bool(client and client.fight),
            "group": len(client.in_group()) if client else 0,
            "leads": bool(client and client.leads_group()),
            "resting": bool(client and client.resting),
            "round": client.round if client else 0,
            "turn": client.turn_name() if client and client.fight else "",
            "battle": client.battle if client and client.fight else "",
            "ap": stats.get("ap"),
            "max_ap": stats.get("max_ap"),
            "mp": stats.get("mp"),
            "foes": client.foes() if client and client.fight else [],
            "activities": [activity.name for activity in self.activities],
        }

    def close(self):
        client = self.client
        if client:
            client.close()
