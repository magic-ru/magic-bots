"""Записываться на арены и держать состав.

Правило добора простое: пока живых нет, все места не занимаем - держим свободным
хотя бы одно, иначе бой начнётся между ботами и человеку будет некуда встать.
Появился человек - добираем состав; пришли ещё - лишние боты уходят.

Список арен обновляет один наблюдатель для каждого уровня и класса. Возможность
подать заявку каждый бот проверяет по своему ответу сервера.

Заявку смена локации переживает, поэтому записанный бот может гулять. А вот бой,
судя по всему, заявку снимает: из мирового боя занятие «бой» старается выйти, а
здесь мы после такого боя переспрашиваем, в силе ли ещё заявка.
"""
import time

from magic_bots.activities.base import Activity
from magic_bots.activities.squad import Squad, as_int

CONFIRM_WAIT = 15.0    # столько ждём подтверждения только что поданной заявки
STATUS_WAIT = 5.0
ENDED = {"CANCEL", "CANCELLED", "WIN", "LOSE", "FINISHED"}
IN_WORLD = {"ADMITTING", "ACTIVE", "PAUSED", "RUNNING"}
SUMMONED = {"WAITING", "READY", "BATTLE"}
KNOWN_STATUSES = ENDED | IN_WORLD | SUMMONED
RUNNING_STATUSES = SUMMONED | {"ACTIVE", "WIN", "LOSE"}


def left(row):
    """Сколько осталось до сбора. Сервер шлёт это в timeout, посекундно."""
    seconds = as_int(row.get("timeout"))
    if seconds is None:
        return "время сбора неизвестно"
    if seconds <= 0:
        return "сбор вот-вот"
    if seconds < 90:
        return "до начала %d сек" % seconds
    return "до начала %d мин" % round(seconds / 60.0)


class ArenaSignup(Activity):
    name = "арена"
    key = "arena"
    when = "normal"    # в бою заявкой заниматься нечем, но ответы сервера слушаем всегда
    every = 1.0
    defaults = {
        "any_level": False,   # годится любая арена, даже с широкой вилкой уровней
        "span": 1,            # насколько широкой может быть вилка: у 5-6 она равна 1
        "tourney": None,      # взять именно эту арену, номером
        "humans": 1,          # сколько мест держать под живых игроков
        "retry": 5.0,         # как часто пробовать записаться заново
    }
    labels = {
        "any_level": "годится любая арена, даже общая",
        "span": "насколько широкой может быть вилка уровней",
        "tourney": "только эта арена, номером",
        "humans": "мест под живых игроков",
        "retry": "как часто пробовать записаться, сек",
    }

    def __init__(self, options=None):
        Activity.__init__(self, options)
        self.bot = None
        self.squad = None
        self.joined = None      # на какую арену подана заявка
        self.last_seen = None   # что уже говорили, чтобы не повторяться
        self.next_try = 0.0
        self.next_moan = 0.0
        self.asked_at = None
        self.join_tag = None
        self.confirmed = None   # на какую арену сервер состояние прислал
        self.checking = 0.0     # до каких пор ждём подтверждения заявки после боя
        self.snapshot_tag = None
        self.snapshot_confirmed = False
        self.transfer_due = 0.0
        self.ready_for = None
        self.closed_claim = None
        self.list_scope = None
        self.eligible = {}
        self.next_list = 0.0

    # ---- вход --------------------------------------------------------------

    def start(self, bot):
        self.bot = bot
        # арены и заявки общие на весь процесс: живых игроков считаем вычитанием
        # своих заявок, и делить этот счёт между составами нельзя
        self.squad = (bot.shared or {}).get("squad") or Squad()
        self.forget()
        self.closed_claim = self.list_scope = None
        self.next_try = self.next_moan = self.next_list = 0.0
        self.eligible.clear()

        client = bot.client
        client.on("GETTOURNEYLIST", self.on_list)
        client.on("GETTOURNEYSTATUS", self.on_status)
        client.on("TOURNEYSTATUS", self.on_status)
        client.on("JOINTOURNEYERROR", self.on_join_error)
        client.on("ERROR", self.on_error)
        client.on("GETCHARINFO", self.on_character)
        client.on("ENDFIGHT", self.on_end)
        existing = (client.char or {}).get("tourney")
        if isinstance(existing, dict) and existing.get("tourney_id"):
            self.joined = self.confirmed = str(existing["tourney_id"])
            self.squad.remember(bot.login, self.joined)
            bot.claim = "арена %s" % self.joined
            self.check_claim()
        if self.scope() is not None:
            self.ask_list()

    def finish(self, bot):
        # уходим из игры - снимаем заявку, иначе человек попадёт в бой с
        # отсутствующим участником и будет ждать его хода до таймаута
        try:
            self.leave("бот уходит из игры")
        finally:
            self.squad.stop_watching(bot.login)

    def reset(self, bot):
        self.squad.stop_watching(bot.login)
        self.forget()

    # ---- что шлёт сервер ---------------------------------------------------

    def scope(self):
        client = self.bot.client
        if self.bot.underground or as_int((client.room or {}).get("instance"), 0):
            return None
        return (as_int((client.stats or {}).get("level"), 0),
                str((client.char or {}).get("class") or "").lower())

    def ask_list(self):
        if not self.bot._can_continue():
            return
        self.next_list = time.monotonic() + STATUS_WAIT
        self.bot.client.send("GETTOURNEYLIST", {})

    def on_list(self, data):
        scope, rows = self.scope(), data.get("list")
        if scope is None or not isinstance(rows, list):
            return
        rows = [row for row in rows if isinstance(row, dict)]
        self.list_scope = scope
        self.eligible = {str(row["tourney_id"]): as_int(row.get("can_join", 1), 0) == 1
                         for row in rows if row.get("tourney_id")}
        self.squad.remember_list(rows, scope, login=self.bot.login)
        if self.joined or self.pick():
            return
        # арены приходят и уходят: пока подходящей нет, ждём молча, но раз в
        # полминуты говорим, что вообще предлагают
        if time.monotonic() >= self.next_moan:
            self.next_moan = time.monotonic() + 30
            level = (self.bot.client.stats or {}).get("level")
            self.bot.say("арены для %s уровня нет; сейчас открыты: %s" %
                         (level, ", ".join("%s %s-%s (%s)" % (r.get("name"), r.get("min_level"),
                                                             r.get("max_level"), r.get("status"))
                                           for r in rows) or "ничего"))

    def on_status(self, data):
        tourney = str(data.get("tourney_id") or "")
        status = data.get("status")
        if not tourney or not isinstance(status, str) or status not in KNOWN_STATUSES:
            return
        if status != "CANCEL":
            arena_status = "RUNNING" if status in RUNNING_STATUSES else status
            if not self.squad.update({**data, "status": arena_status}):
                return
        if status in ENDED:
            if self.joined == tourney:
                self.forget(closed=True)
            return

        if (not self.bot._can_continue() or self.joined not in (None, tourney)
                or self.closed_claim == tourney):
            return
        if not self.joined:
            self.joined = tourney
            self.bot.say("заявка уже подана, подхватываю её")
        if self.confirmed != tourney or self.bot.waiting:
            self.bot.doing = "записан на арену %s" % tourney
        self.bot.claim = "арена %s" % tourney
        self.confirmed = tourney
        self.join_tag = None
        self.checking = 0.0
        self.snapshot_tag = None
        self.squad.remember(self.bot.login, tourney)
        self.show(data)

        if status != "WAITING":
            self.ready_for = None
        if status in IN_WORLD:
            self.bot.summoned = None
            self.bot.waiting = None
            self.transfer_due = 0.0
            return

        self.bot.summoned = "арена %s" % tourney
        if self.bot.client.fight:
            self.bot.waiting = None
            self.transfer_due = 0.0
        else:
            self.bot.waiting = "перенос на арену"
            self.bot.doing = "жду переноса на арену"
            if not self.transfer_due:
                timeout = as_int(data.get("timeout"), 0)
                self.transfer_due = time.monotonic() + (timeout if timeout > 0 else STATUS_WAIT)
        ready_for = tourney, str(data.get("tour") or "")
        if (status == "WAITING" and self.ready_for != ready_for
                and self.bot._can_continue()):
            self.ready_for = ready_for
            self.bot.client.send("READYTOURNEY", {"tourney_id": tourney})

    def on_join_error(self, data):
        tourney = str(data.get("tourney_id") or "")
        if (self.joined and self.confirmed != self.joined
                and (not tourney or tourney == self.joined)):
            self.bot.say("сервер отклонил заявку на арену")
            self.forget()

    def on_error(self, data):
        if self.join_tag is not None and str(data.get("tag")) == self.join_tag:
            self.on_join_error(data)

    def on_end(self, data):
        if not self.joined:
            return
        result = data.get("tourneystatus")
        if result in ("wintourney", "losetourney"):
            self.bot.say("арена отыграна")
            self.forget(closed=True)
            return
        if result == "nexttour":
            self.bot.summoned = self.bot.waiting = self.ready_for = None
            self.transfer_due = 0.0
        self.check_claim()

    def check_claim(self, wait=STATUS_WAIT):
        if not self.bot._can_continue():
            return
        self.checking = time.monotonic() + wait
        self.snapshot_confirmed = False
        client = self.bot.client
        client.send("GETTOURNEYSTATUS", {"tourney_id": self.joined})
        params = {"id": client.wire_uid} if client.wire_uid is not None else {}
        self.snapshot_tag = client.send_player("GETCHARINFO", params)

    def on_character(self, data):
        if not self.checking or (self.snapshot_tag is not None
                                 and str(data.get("tag")) != self.snapshot_tag):
            return
        char = data.get("char")
        if not isinstance(char, dict) or "tourney" not in char:
            return
        existing = char["tourney"]
        if existing is None:
            self.forget(closed=True)
            return
        if isinstance(existing, dict) and existing.get("tourney_id"):
            tourney = str(existing["tourney_id"])
            if self.joined != tourney:
                self.forget(closed=True)
                self.joined = tourney
                self.check_claim()
            else:
                self.snapshot_confirmed = True
            self.confirmed = tourney
            self.bot.claim = "арена %s" % tourney
            self.squad.remember(self.bot.login, tourney)

    def show(self, row):
        mark = (row.get("tourney_id"), row.get("status"), row.get("claims"))
        if mark == self.last_seen:
            return
        self.last_seen = mark
        self.bot.say("арена %s: %s, заявок %s из %s (живых %d), %s" %
                     (row.get("tourney_id"), row.get("status"), row.get("claims"),
                      row.get("req_claims"), self.squad.humans(row.get("tourney_id")),
                      left(row)))

    # ---- выбор арены -------------------------------------------------------

    def pick(self):
        """Арена, на которую этому боту стоит записаться.

        Уровень бота спрашиваем у сервера, поэтому один и тот же состав годится для
        персонажей любого уровня. Смотрим на ширину вилки: 5-6 боту пятого уровня
        подходит, а общая 2-25 - нет, там встретят двадцатыми. Из подходящих берём
        ту, где вилка уже, а при равной - где до боя не хватает меньше заявок.
        """
        scope = self.scope()
        if scope is None or scope != self.list_scope or not scope[0]:
            return None
        level, _ = scope
        wanted = self.options["tourney"]
        best = None
        for row in self.squad.arenas_known(scope):
            tourney = str(row.get("tourney_id"))
            if row.get("status") != "ADMITTING" or not self.eligible.get(tourney):
                continue
            low = as_int(row.get("min_level") or 0)
            high = as_int(row.get("max_level") or 99)
            if low is None or high is None or not (low <= level <= high):
                continue
            required = as_int(row.get("req_claims"), 0)
            claimed = as_int(row.get("claims", 0))
            if claimed is None or not 0 <= claimed < required:
                continue
            if wanted is not None:
                if tourney == str(wanted):
                    return row
                continue
            if not self.options["any_level"] and high - low > int(self.options["span"]):
                continue
            mark = (high - low, required - claimed)
            if best is None or mark < best[0]:
                best = (mark, row)
        return best[1] if best else None

    # ---- заявка ------------------------------------------------------------

    def step(self, bot):
        if not bot._can_continue():
            return None
        now = time.monotonic()
        scope = self.scope()
        if scope is None:
            self.squad.stop_watching(bot.login)
            self.list_scope = None
        elif self.squad.watching(bot.login, scope=scope):
            self.ask_list()
        elif (not self.joined and now >= self.next_list
              and (scope != self.list_scope or (not self.pick() and self.squad.arenas_known(scope)))):
            self.ask_list()

        if (self.joined and self.asked_at is not None and self.confirmed != self.joined
                and now - self.asked_at >= CONFIRM_WAIT):
            # Повторный JOIN отзывает прежнюю заявку и заново списывает взнос.
            bot.say("заявку не подтвердили за %d сек, уточняю у сервера" % CONFIRM_WAIT)
            self.asked_at = None
            self.check_claim()
            return None

        if self.checking and now >= self.checking:
            bot.waiting = bot.summoned = None
            self.transfer_due = 0.0
            if self.snapshot_confirmed:
                self.checking = 0.0
                self.snapshot_tag = None
            else:
                if bot.claim:
                    bot.say("сервер не подтвердил прежнюю заявку")
                bot.claim = None
                self.check_claim(wait=CONFIRM_WAIT)
            return None

        if not self.checking and self.transfer_due and now >= self.transfer_due:
            self.transfer_due = 0.0
            self.check_claim()

        if self.joined:
            # состав меняется до последней секунды, но только пока идёт набор:
            # когда бой объявлен, счётчик заявок уже ничего не значит
            if (self.confirmed == self.joined and not self.checking
                    and self.squad.arena(self.joined).get("status") == "ADMITTING"):
                leaving, why = self.squad.surplus(self.joined, self.options["humans"])
                if bot.login in leaving:
                    self.leave(why)
            return None

        if now >= self.next_try:
            self.next_try = now + float(self.options["retry"])
            self.join(bot)
        return None

    def join(self, bot):
        if self.joined or not bot._can_continue():
            return False
        row = self.pick()
        if not row:
            return False
        tourney = str(row.get("tourney_id"))
        fees = row.get("fee") or {}
        fee = as_int(fees.get("money", 0)) if isinstance(fees, dict) else None
        money = as_int((bot.client.char or {}).get("money"))
        if fee is None or fee < 0:
            return False
        if money is not None and money < fee:
            bot.say("не хватает денег: есть %s, нужно %s" % (money, fee))
            return False
        allowed, why = self.squad.may_join(bot.login, tourney, self.options["humans"])
        if not allowed:
            return False

        bot.say(why)
        if not bot._can_continue():
            self.squad.dropped(bot.login, tourney)
            return False
        # заявку помним до отправки: ответ придёт раньше, чем мы вернёмся из pump,
        # и иначе бот решит, что подхватил чужую
        self.joined = tourney
        self.asked_at = time.monotonic()
        self.confirmed = None
        self.closed_claim = None
        bot.doing = "жду подтверждения заявки"
        self.join_tag = bot.client.send_player("JOINTOURNEY", {"tourney_id": tourney})
        bot.client.until(lambda: self.confirmed == tourney or self.joined != tourney, 1.5)
        return self.joined == tourney

    def leave(self, why):
        if not self.joined:
            return
        self.bot.say("снимаюсь с арены: %s" % why)
        try:
            self.bot.client.send("LEAVETOURNEY", {"tourney_id": self.joined})
        finally:
            self.forget(closed=True)
        self.bot.pump(0.2)

    def forget(self, *, closed=False):
        """Заявки больше нет: ни у нас, ни в общем счёте."""
        self.squad.dropped(self.bot.login, self.joined)
        if closed:
            self.closed_claim = self.joined
        self.joined = self.confirmed = None
        self.last_seen = self.asked_at = self.join_tag = self.ready_for = self.snapshot_tag = None
        self.snapshot_confirmed = False
        self.checking = self.transfer_due = 0.0
        self.bot.claim = None
        self.bot.summoned = None
        self.bot.waiting = None
