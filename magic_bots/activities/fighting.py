"""Вести бой.

Не занятие по выбору, а рефлекс: подключается всегда, потому что если бой начался,
драться надо - хоть на арене, хоть если напали посреди дороги.

Тут же держится боевая готовность: книга заклинаний. В боевой комнате сервер
отдаёт её пустой, поэтому спрашиваем в мире, а в бою берём запас с диска.

Особый случай - мировой бой с поданной заявкой на арену. Смену локации заявка
переживает, а бой, судя по всему, снимает, поэтому из такой драки лучше выйти:
пробуем CHARRETREAT, и только если сервер не выпускает - дерёмся.
"""
import time

from magic_bots.activities.base import Activity
from magic_bots.client import person_uid
from magic_bots.combat.abilities import Spellbook
from magic_bots.combat.brain import Brain, in_turn, turn_key


class Fighting(Activity):
    name = "бой"
    key = "fight"
    when = "any"        # в бою - драться, в мире - следить за книгой
    every = 5.0
    defaults = {
        "retreat": True,    # уходить из мирового боя, если записан на арену
        "retries": 2,       # сколько раз пробовать уйти, прежде чем драться
        "hold": 8.0,        # сколько держать расстановку, дожидаясь своих, сек
    }
    labels = {
        "retreat": "уходить из мирового боя, если записан на арену",
        "retries": "сколько раз пробовать уйти",
        "hold": "сколько держать расстановку, дожидаясь своих, сек",
    }

    def __init__(self, options=None):
        Activity.__init__(self, options)
        self.bot = None
        self.brain = None
        self.book = None
        self.placed = False
        self.placing = 0.0     # когда началась расстановка: держим её для своих
        self.retreats = 0

    # ---- вход --------------------------------------------------------------

    def start(self, bot):
        client = bot.client
        self.bot = bot
        self.brain = Brain(client, log=bot.say, human=bot.human, can_continue=bot._can_continue)
        self.book = Spellbook(client, bot.login, log=bot.say)
        self.reset(bot)

        client.on("STARTFIGHT", self.on_fight)
        client.on("ENDFIGHT", self.on_end)
        client.on("STARTPLACEMENT", self.on_placement)
        client.on("GETBATTLEINFO", self.on_battle)
        client.on("PLACEFINISH", self.on_place_finish)

        if not bot._can_continue():
            return
        client.send("GETSPELLBOOK", {})
        # подключиться могли посреди боя, когда STARTFIGHT давно прошёл: сервер
        # начинает слать ходы, только когда спросишь его о бое
        if bot._can_continue():
            client.send("GETBATTLEINFO", {})
            client.until(lambda: client.abilities or not bot._can_continue(), 2.0)
            if bot._can_continue():
                self.brain.learn(self.book.rows())

    def reset(self, bot):
        self.placed = False
        self.placing = 0.0
        self.retreats = 0

    # ---- что шлёт сервер ---------------------------------------------------

    def on_fight(self, data):
        self.placement_closed()
        self.bot.say("бой начался")
        if self.bot._can_continue():
            self.bot.client.send("GETBATTLEINFO", {})

    def on_end(self, data):
        self.bot.say("бой окончен")
        self.reset(self.bot)

    def on_placement(self, data):
        """Сервер объявил расстановку. Место не выбираем, но своих подождём."""
        self.hold_placement()

    def on_battle(self, data):
        """Перед боем идёт расстановка, и её надо закрыть - иначе бой не начнётся.

        Отдельного пакета о ней нет: в мировом бою сервер только переносит в
        боевую комнату, а что там расстановка - видно лишь отсюда. Поэтому
        состояние боя и спрашивается при каждом переносе.
        """
        status = data.get("status")
        if status in ("placement", "fight"):
            self.bot.say("бой: %s" % status)
        if status == "placement":
            self.hold_placement()
        elif status == "fight":
            self.placement_closed()

    def on_place_finish(self, data):
        if data.get("result") in (180, "180"):
            self.placement_closed()

    def hold_placement(self):
        """Расстановку не закрываем сразу: товарищей ещё зовут в этот бой.

        Закроешь мгновенно - и опоздавшие останутся снаружи: как только все
        закрыли расстановку, сервер начинает бой, а тем, кто не успел ответить,
        отвечает за них «нет». Поэтому держим, пока свои не соберутся.
        """
        if self.placed or self.placing:
            return
        self.placing = time.time()
        self.bot.doing = "расстановка: жду своих"

    def placement_done(self):
        """Пора ли закрывать расстановку."""
        client = self.bot.client
        mates = set(client.in_group())
        if len(mates) > 1:
            here = {person_uid(oid) for oid, _, _ in client.things("person")}
            here.add(client.uid)
            if mates <= here:
                return "все свои на месте"
        waited = time.time() - self.placing
        if waited > float(self.options["hold"] or 0):
            return "больше ждать нечего"
        if 0 < client.place_left <= 5:
            return "время расстановки кончается"
        return ""

    def placement_closed(self):
        self.placed = True
        self.placing = 0.0

    def finish_placement(self, why=""):
        if self.placed or not self.bot._can_continue():
            return
        self.placement_closed()
        if why:
            self.bot.say("расстановка: %s" % why)
        self.brain.place(self.bot.field)

    # ---- ход ---------------------------------------------------------------

    def urgent(self, bot):
        return bool(bot.client.my_turn)

    def step(self, bot):
        if not bot._can_continue():
            return None
        if bot.client.my_turn:
            self.placement_closed()
            self.play(bot)
            return None
        if self.placing and not self.placed:
            why = self.placement_done()
            if why:
                self.finish_placement(why)
            return 1.0
        if not bot.client.fight and not self.brain.abilities:
            # книгу спрашиваем только в мире: в боевой комнате она приходит пустой
            if bot._can_continue() and self.book.ask():
                bot.client.until(lambda: bot.client.abilities or not bot._can_continue(), 1.5)
                if bot._can_continue():
                    self.brain.learn(self.book.rows())
        return None

    def play(self, bot):
        client = bot.client
        turn = turn_key(client)
        if not bot._can_continue():
            return
        # свой ход человек начинает не мгновенно: сперва смотрит на поле
        bot.linger("turn")
        if not bot._can_continue() or not in_turn(client, turn):
            return
        if self.dodge(bot):
            return
        bot.doing = "бой: мой ход"
        try:
            self.brain.take_turn(bot.field)
        except (ConnectionError, OSError, TimeoutError):
            raise
        except Exception as exc:
            bot.say("ход не доигран: %s" % exc)
        if bot._can_continue() and in_turn(client, turn):
            bot.say("заканчиваю ход")
            if bot._can_continue():
                client.finish_turn()

    def dodge(self, bot):
        """Мировой бой при поданной заявке: выйти, а не драться.

        На арене (bot.summoned) дерёмся в полную силу - там за это и записывались.
        """
        if not self.options["retreat"] or bot.summoned or not bot.claim:
            return False
        self.retreats += 1
        if self.retreats > int(self.options["retries"]):
            bot.say("отступить не вышло, придётся драться")
            return False

        bot.doing = "отступаю, берегу заявку"
        bot.say("бой в мире, а я записан на арену - отступаю (попытка %d)" % self.retreats)
        client = bot.client
        turn = turn_key(client)
        if not bot._can_continue() or not in_turn(client, turn):
            return True
        client.retreat()
        # ждём, отпустит ли: сервер отвечает концом боя, а не молчанием
        bot.until(lambda: not client.fight, 1.5)
        if client.fight and in_turn(client, turn) and bot._can_continue():
            # не выпустил - ход всё равно закрываем, иначе круг растянется на таймаут
            client.finish_turn()
        return True
