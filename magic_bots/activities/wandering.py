"""Жизнь бота вне арены: ходит по локациям, заглядывает к NPC, стоит и глазеет.

Смысл простой - чтобы в мире кто-то был. Бот смотрит, что есть в комнате, и
придумывает себе занятие: подойти к торговке и постоять рядом, добрести до выхода
и уйти в соседнюю локацию, просто прогуляться по свободным клеткам.

Ходьба, переходы и разговоры лежат в magic_bots/travel.py - там же их берёт данж. Здесь
только выбор, чем заняться.
"""
import math
import random

from magic_bots import travel
from magic_bots.activities.base import Activity


class Wandering(Activity):
    name = "прогулка"
    key = "wander"
    when = "normal"
    every = 1.0        # дело выбираем сразу, а паузу возвращаем из самого дела
    defaults = {
        "pause": [8.0, 20.0],   # сколько стоять между делами
        "spread": 3,            # до скольких переходов сделать на расселении
        "roam": True,           # уходить в соседние локации или сидеть в своей
    }
    labels = {
        "pause": "пауза между делами, сек: от и до",
        "spread": "до скольких переходов на расселении",
        "roam": "уходить в соседние локации",
    }

    def __init__(self, options=None):
        Activity.__init__(self, options)
        pause = self.options["pause"]
        try:
            if (not isinstance(pause, (list, tuple)) or len(pause) != 2 or
                    any(type(value) not in (int, float) or value < 0 or not math.isfinite(value)
                        for value in pause)):
                raise ValueError
            self.spread = max(0, int(self.options["spread"] or 0)) if self.options["roam"] else 0
        except (OverflowError, TypeError, ValueError):
            raise ValueError("прогулка: неверная пауза или число переходов") from None
        self.spread_left = None    # None - ещё не расселялись

    def start(self, bot):
        if self.spread_left is None:
            # все заходят в одну локацию, и без расселения мир выглядит так, будто
            # десять человек столпились у одной торговки. Каждому своё число
            # переходов, чтобы разъехались по карте
            self.spread_left = random.randint(1, self.spread) if self.spread else 0

    def allowed(self, bot):
        # пока вот-вот перенесут на арену, долгих дел не начинаем
        return (bot.client is not None and Activity.allowed(self, bot)
                and not bot.client.my_turn and not bot.waiting and not bot.stopping())

    # ---- чем заняться ------------------------------------------------------

    def step(self, bot):
        if not self.allowed(bot):
            return 0.0
        self.start(bot)
        if self.spread_left > 0:
            bot.doing = "расселяюсь"
            moved = travel.take_exit(bot)
            if not self.allowed(bot):
                return 0.0
            if moved:
                self.spread_left -= 1
                return 3.0
            self.spread_left = 0

        random.choice(self.chores(bot))(bot)
        if not self.allowed(bot):
            return 0.0
        bot.doing = "стою без дела"
        return random.uniform(*self.options["pause"])

    def chores(self, bot):
        """Дела на выбор. Где людно - охотнее уходим дальше."""
        jobs = [self.visit_npc] * 4 + [self.stroll] * 4
        if self.options["roam"]:
            crowd = len(bot.client.things("person"))
            jobs += [self.go_away] * (1 if crowd < 3 else 3)
        return jobs

    def visit_npc(self, bot):
        """Подойти к неигровому персонажу и постоять рядом, как у прилавка."""
        if not self.allowed(bot):
            return False
        folk = bot.client.things("npc", "activeobject")
        if not folk:
            return False
        oid, obj, cell = random.choice(folk)
        who = obj.get("name") or oid
        bot.doing = "иду к «%s»" % who
        bot.say("иду к «%s»" % who)
        if not travel.walk_to(bot, cell) or not self.allowed(bot):
            return False
        if travel.touch(bot, oid) != 0 or not self.allowed(bot):
            return False
        idle = random.uniform(*self.options["pause"])
        bot.doing = "стою у «%s»" % who
        bot.say("стою у «%s» %d сек" % (who, idle))
        return bot.rest(idle)

    def stroll(self, bot):
        """Просто пройтись по свободным клеткам поблизости."""
        near = travel.free_cells_near(bot)
        if not near:
            return False
        spot = random.choice(near)
        bot.doing = "гуляю до %s" % (spot,)
        bot.say("гуляю до %s" % (spot,))
        return travel.walk_to(bot, spot, stop_next_to=False)

    def go_away(self, bot):
        """Уйти в соседнюю локацию. Заявку на арену переход не снимает."""
        return travel.take_exit(bot)
