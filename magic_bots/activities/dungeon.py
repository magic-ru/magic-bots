"""Поход в подземелье: собраться группой у входа и пройти комнаты.

Устроено подземелье так. Вход - обычный объект в комнате мира: тронул и оказался
внутри, в своей копии данжа. Копия привязана к группе, поэтому спутники, тронув
тот же вход, попадают не в соседнюю пещеру, а к тебе.

Отсюда и порядок: бот приходит к входу, ждёт там попутчиков, соглашается, когда
его зовут в группу, и как только их двое - идёт внутрь. Кто из ботов зовёт, они
решают между собой (magic_bots/activities/party.py); приглашение живого игрока
принимают так же охотно, как приглашение своего.

Внутри дорогу сторожат мобы: пока страж жив, он моб, а как убьют - его место
становится переходом в следующую комнату. Дерутся всей группой: кто первым тронул
стража, тот и начал бой, а у остальных членов группы сервер спрашивает, идут ли
они драться, и клиент отвечает сразу (magic_bots/client.py) - промолчишь, и
товарищ останется один. Последний страж - босс, его труп выбрасывает наружу.

Дорогу до входа подсказывает карта (magic_bots/atlas.py).
"""
import time

from magic_bots import atlas, travel
from magic_bots.activities.base import Activity
from magic_bots.activities.party import MAX_SIZE, MIN_SIZE, Party
from magic_bots.client import ServerError, person_uid

FORWARD = "incubator-"     # труп стража: переход вглубь подземелья
WAY_OUT = "instanceexit-"  # выход наружу, стоит в первой комнате
ALONE_OUT = 15.0           # сколько терпеть подземелье без группы, сек
INVITE_WAIT = 15.0         # пока ждём ответа, не затираем приглашение на сервере


class Dungeon(Activity):
    name = "данж"
    key = "dungeon"
    when = "normal"
    every = 4.0
    defaults = {
        "world": "noob_dungeon",   # какое подземелье: имя из карты
        "size": 4,                 # с кем идти: 1 в одиночку, 2-5 в группе
        "invite": True,            # звать попутчиков самому или ждать приглашения
        "levels": [4, 8],          # кому по силам: уровень от и до
        "hp_ready": 100,           # с каким здоровьем идти дальше, % от полного
        "snack": "Шоколадный батончик",   # что съесть вместо отдыха; пусто - ничего
        "wait_mates": 60.0,        # сколько ждать товарищей в комнате, сек
        "lead": False,             # лезть в драку первым, не дожидаясь лидера
        "boss": True,              # нападать на босса самим или ждать своих
        "minutes": 40,             # сколько ходить, прежде чем выйти ни с чем
        "again": 0.0,              # пауза между походами, сек; 0 - сразу заново
    }
    labels = {
        "world": "какое подземелье",
        "size": "сколько человек идёт (1 — в одиночку, 2-5 — группой)",
        "invite": "звать попутчиков самому",
        "levels": "кому по силам: уровень от и до",
        "hp_ready": "с каким здоровьем идти дальше, % от полного",
        "snack": "что съесть вместо отдыха",
        "wait_mates": "сколько ждать товарищей в комнате, сек",
        "lead": "лезть в драку первым, не дожидаясь лидера",
        "boss": "нападать на босса самим",
        "minutes": "сколько ходить, прежде чем выйти",
        "again": "пауза между походами, сек",
    }

    def __init__(self, options=None):
        Activity.__init__(self, options)
        self.since = 0.0        # когда вошли: по нему и считаем, не пора ли назад
        self.inside = False     # были ли внутри на прошлом шаге
        self.rested = 0.0       # до какого времени отдыхаем после похода
        self.alone = 0.0        # с какого времени ждём товарищей в комнате
        self.ready = None       # за какую комнату уже сказали своим «+»
        self.skip = set()       # кого сервер трогать не даёт: чужие духи и прочее
        self.hungry = True      # стоит ли ещё заглядывать в сумку за припасом
        self.finished = False   # босс повержен: дальше только на выход
        self.room = None        # где были на прошлом шаге: сменилась - ждём заново
        self.settled = None     # в какой комнате уже отошли от двери
        self.crying = False     # своим уже сказано, что идём лечиться
        self.asked = 0.0        # когда в последний раз спрашивали состав группы
        self.pending_invite = None
        self.invite_until = 0.0
        self.solo = 0.0         # с какого времени мы в подземелье без группы
        self.said = set()       # о чём уже сказали: не повторяться каждый шаг

    # ---- что вокруг --------------------------------------------------------

    def party(self, bot):
        return bot.shared.setdefault("party", Party())

    def once(self, bot, key, message):
        """Сказать то, что не меняется, - один раз за заход."""
        if key not in self.said:
            self.said.add(key)
            bot.say(message)

    def fits(self, bot):
        """По уровню ли нам это подземелье."""
        levels = self.options["levels"] or []
        level = int((bot.client.stats or {}).get("level") or 0)
        low = int(levels[0]) if len(levels) > 0 else 0
        high = int(levels[1]) if len(levels) > 1 else 0
        if low and level < low:
            return False, "туда пускают с %d уровня, а я %d" % (low, level)
        if high and level > high:
            return False, "туда пускают до %d уровня, а я уже %d" % (high, level)
        return True, ""

    def watch_group(self, bot, every=20.0):
        """Переспросить, кто в группе и кто её ведёт.

        Лидерство передают на ходу, а лидера, ушедшего из сети, сервер меняет сам.
        Уведомление можно и пропустить - в бою мы своё состояние обновляем редко, -
        поэтому состав спрашиваем время от времени сами.
        """
        now = time.monotonic()
        if now - self.asked < every:
            return
        self.asked = now
        bot.client.ask_group()

    def want(self):
        """Сколько человек хотим в группе. Единица - ходим в одиночку."""
        return max(1, min(MAX_SIZE, int(self.options["size"] or MIN_SIZE)))

    def deep(self, bot, chart):
        """Мы внутри подземелья? Комнаты инстанса лежат в своём мире."""
        return (bot.client.room.get("instance") not in (0, "0")
                and chart.world(bot.room_id) == self.options["world"])

    # ---- работа ------------------------------------------------------------

    def allowed(self, bot):
        return Activity.allowed(self, bot) and not getattr(bot, "waiting", None)

    def step(self, bot):
        chart = atlas.load()
        if not chart:
            self.once(bot, "atlas", "карты нет, дороги в подземелье не знаю: "
                                    "сними её - main.py atlas")
            return 600.0
        plan = chart.dungeon(self.options["world"])
        if not plan:
            self.once(bot, "plan", "подземелья «%s» на карте нет" % self.options["world"])
            return 600.0

        if bot.room_id is None or str(bot.client.room.get("room_id")) != str(bot.room_id):
            bot.client.ask_room()
            return 2.0
        self.watch_group(bot)
        if self.deep(bot, chart):
            return self.raid(bot, chart, plan)
        if self.inside:
            return self.came_back(bot)
        return self.gather(bot, chart, plan)

    # ---- у входа -----------------------------------------------------------

    def gather(self, bot, chart, plan):
        """Дойти до входа, собрать группу и войти."""
        party = self.party(bot)
        fine, why = self.fits(bot)
        if not fine:
            party.gone(bot.login)
            self.once(bot, "level", "в подземелье не пойду: %s" % why)
            return 600.0
        remaining = self.rested - time.monotonic()
        if remaining > 0:
            party.gone(bot.login)
            bot.doing = "отдыхаю после похода"
            return remaining

        if str(bot.room_id) != str(plan["from"]):
            party.gone(bot.login)
            bot.doing = "иду к входу в подземелье"
            if not travel.go_to(bot, plan["from"], chart):
                return 15.0
            return 2.0

        want = self.want()
        if want > 1 and bot.client.invited:
            accepted = self.take_invite(bot)
            if (bot.stopping() or not self.allowed(bot)
                    or str(bot.room_id) != str(plan["from"])):
                party.gone(bot.login)
                return 2.0
            if accepted and not bot.client.in_group():
                party.gone(bot.login)
                bot.doing = "жду состав группы"
                return 3.0
        members = set(bot.client.in_group())
        crowd = len(members)

        # идём, когда собрались те, кого ждали: с size = 1 - в одиночку (сервер
        # пускает и одного), с size = 3 - когда в группе трое. Вход каждый трогает
        # сам, но копия у группы общая, так что отставший войдёт следом
        if want == 1 or crowd >= want:
            party.gone(bot.login)
            if want == 1 and crowd:
                bot.client.leave_group()
            bot.say("иду внутрь один" if want == 1 else "нас %d - идём внутрь" % crowd)
            return self.enter(bot, chart, plan)

        can_invite = self.options["invite"] and (not crowd or bot.client.leads_group())
        if crowd and not can_invite:
            party.gone(bot.login)
        else:
            party.wait(bot.login, bot.client.uid, str(self.options["world"]), free=not crowd)

        if can_invite and party.calling(bot.login):
            if self.pending_invite not in members and time.monotonic() < self.invite_until:
                bot.doing = "жду ответа на приглашение"
                return 3.0
            mates = [uid for _, uid in party.mates(bot.login) if uid not in members]
            if mates:
                next_mate = 0
                if self.pending_invite in mates:
                    next_mate = (mates.index(self.pending_invite) + 1) % len(mates)
                return self.call_mate(bot, mates[next_mate])

        bot.doing = ("жду попутчиков: нас %d из %d" % (crowd, want) if crowd
                     else ("жду попутчиков" if can_invite else "жду, кто позовёт в группу"))
        self.settle(bot)
        return 3.0

    def settle(self, bot):
        """Встать поудобнее там, где остаёмся: не на самой клетке перехода."""
        if self.settled == bot.room_id:
            return
        room = bot.room_id
        if travel.step_aside(bot) and bot.room_id == room:
            self.settled = room

    def take_invite(self, bot):
        """Зовут в группу - соглашаемся, кто бы ни звал: свой или живой игрок."""
        client = bot.client
        invited = client.invited
        uid = invited and invited.get("uid")
        if not uid or uid == client.uid or client.in_group() or bot.stopping() or not self.allowed(bot):
            return False
        room = bot.room_id
        if (bot.linger("think") is False or (client.invited or {}).get("uid") != uid or client.in_group()
                or bot.room_id != room or bot.stopping() or not self.allowed(bot)):
            return False
        bot.say("иду в группу к «%s»" % (invited.get("name") or uid))
        client.answer_invite(uid, True)
        # ждём не время, а сам состав: за согласием сервер присылает его сразу,
        # а молчит - переспрашиваем
        if (not client.until(lambda: len(client.in_group()) >= MIN_SIZE, 3.0)
                and not bot.stopping() and self.allowed(bot)):
            client.ask_group()
            client.until(lambda: len(client.in_group()) >= MIN_SIZE, 2.0)
        return True

    def call_mate(self, bot, uid):
        """Позвать одного из попутчиков у входа."""
        bot.doing = "собираю группу"
        bot.client.invite(uid)
        self.pending_invite = uid
        self.invite_until = time.monotonic() + INVITE_WAIT
        bot.linger("think")
        bot.client.until(lambda: uid in bot.client.in_group(), 2.0)
        return 4.0

    def enter(self, bot, chart, plan):
        """Войти: вход трогает каждый сам, а копия подземелья у группы общая."""
        gate = chart.gate(plan["from"], self.options["world"])
        if not gate:
            self.once(bot, "gate", "вход в «%s» на карте не отмечен" % plan.get("name"))
            return 600.0
        cell = travel.door_cell(bot, gate["id"], gate.get("at"))
        if not cell:
            bot.say("вход в подземелье не нашёлся, подожду")
            return 30.0
        bot.doing = "вхожу в подземелье"
        if (not travel.use_exit(bot, gate["id"], cell, "в «%s»" % plan.get("name"))
                or not self.deep(bot, chart)):
            return 20.0
        self.since = time.monotonic()
        return 3.0

    def came_back(self, bot):
        """Поход кончился: выйти из группы и отдохнуть перед следующим.

        Из группы уходим уже снаружи: пока идёшь на выход, она ещё нужна - и
        чтобы поблагодарить в общий чат, и чтобы не отстать от своих.
        """
        self.reset(bot)
        self.since = 0.0
        bot.underground = False
        bot.say("вышел из подземелья")
        if bot.client.in_group():
            bot.say("выхожу из группы")
            bot.client.leave_group()
        # паузу не держим: вышли - и снова ждём приглашения у входа, чтобы пойти
        # следующим составом
        self.rested = time.monotonic() + float(self.options["again"] or 0)
        bot.doing = "жду следующего похода"
        return max(1.0, float(self.options["again"] or 0))

    # ---- внутри ------------------------------------------------------------

    def raid(self, bot, chart, plan):
        """Шаг по подземелью: отдышаться, дождаться своих, драться, идти вглубь."""
        bot.underground = True
        if not self.inside:
            self.inside = True
            self.since = self.since or time.monotonic()
            self.party(bot).gone(bot.login)
            bot.say("я в подземелье, комната «%s»" % chart.name(bot.room_id))
        bot.doing = "в подземелье, «%s»" % chart.name(bot.room_id)
        if self.room != bot.room_id:
            self.room, self.alone = bot.room_id, 0.0
            self.skip.clear()
            self.hungry = True      # в новой комнате в сумку заглянем заново

        if (bot.client.stats or {}).get("hp") is not None and bot.client.health()[0] <= 0:
            bot.doing = "жду возвращения после гибели"
            bot.client.refresh_self()
            return 2.0

        minutes = float(self.options["minutes"] or 0)
        if minutes and time.monotonic() - self.since > minutes * 60:
            return self.leave(bot, "хожу дольше %d минут, выхожу" % minutes, chart, plan)

        # копия подземелья заводится на группу, так что без неё тут делать нечего:
        # бот остался бы драться со стражами один. Так бывает после перезапуска и
        # когда группа распалась. Ждём немного - состав мог и не доехать, - а потом
        # выходим наружу и собираемся заново
        if self.want() >= MIN_SIZE and len(bot.client.in_group()) < MIN_SIZE:
            if not self.solo:
                self.solo = time.monotonic()
                bot.client.ask_group()
                return 2.0
            if time.monotonic() - self.solo > ALONE_OUT:
                # время не сбрасываем: пока идём к выходу, ждать эти секунды в
                # каждой комнате заново незачем, а сказать о том хватит и раза
                self.once(bot, "solo", "остался без группы, выхожу")
                return self.leave(bot, "", chart, plan)
            return 2.0
        if self.solo:
            self.solo = 0.0
            self.said.discard("solo")   # снова в группе: в другой раз скажем заново

        # босса добили - поход кончен, и здоровье уже неважно: благодарим и на
        # выход, ближайшей дверью
        if self.finished or self.beaten(bot, plan):
            return self.done(bot, chart, plan)

        # раненым дальше нельзя: следующий страж не легче предыдущего
        if not bot.client.full_health(self.options["hp_ready"]):
            return self.mend(bot, chart, plan)
        self.crying = False
        if bot.client.resting:
            bot.client.stand()
            hp, most = bot.client.health()
            bot.say("отдышался: %d из %d, иду дальше" % (hp, most))
            bot.linger("think")
        guard = travel.nearest_mob(bot, self.skip)
        if guard:
            # стою в комнате со стражем и здоров - значит готов, о чём и говорю
            if self.ready != bot.room_id:
                self.ready = bot.room_id
                self.tell(bot, "+")
            if self.at_boss(bot, plan) and not self.options["boss"]:
                # дорогу расчистили, а босса ждём бить вместе: с него и падает всё
                # ценное, и в одиночку он не по зубам
                self.once(bot, "hold", "стою у босса, без своих не начинаю")
                bot.doing = "жду своих у босса"
                self.settle(bot)
                return 5.0
            if not self.may_start(bot):
                # в группе первым лезет лидер, остальные подхватывают: сервер сам
                # позовёт нас в его драку, и мы согласимся. Стоим где стояли -
                # подходить к стражу незачем, в бой зовут по комнате
                bot.doing = "жду, когда начнут"
                self.settle(bot)
                return 3.0
            # а вот начинающему есть смысл подождать: в драку сервер позовёт лишь
            # тех, кто в этой же комнате, и отставший останется без боя
            if not self.together(bot):
                bot.doing = "жду товарищей"
                self.settle(bot)
                return 5.0
            oid, obj, cell = guard
            who = obj.get("name") or oid
            bot.doing = "бью «%s»" % who
            bot.say("нападаю на «%s»" % who)
            answer = travel.attack(bot, oid, cell)
            if answer in (162, "162"):
                # 162 - трогать нельзя: это не страж, а чей-нибудь дух. Второй раз
                # к нему не пойдём, иначе так и будем топтаться вокруг
                self.skip.add(oid)
                bot.say("«%s» не трогается (ответ %s), обхожу" % (who, answer))
            return 4.0

        # стража убили - его место стало проходом вглубь. Своих тут не ждём: они
        # ушли вперёд, там и встретимся
        for oid, _, cell in bot.client.things("exit"):
            if oid.startswith(FORWARD):
                bot.doing = "иду вглубь"
                travel.use_exit(bot, oid, cell, "вглубь подземелья")
                # в новой комнате осматриваемся сразу: там может стоять страж, и
                # сказать своим «готов» надо раньше, чем начнётся бой
                return 1.0

        # ни стража, ни прохода: либо страж вот-вот появится, либо товарищ уже
        # дерётся и нас позовут к нему - подождём
        bot.doing = "жду стража"
        return 8.0

    def mend(self, bot, chart, plan):
        """Отлежаться. Отдых идёт быстрее у входа, поэтому лечимся в первой комнате.

        Само по себе здоровье не прибывает: сервер начисляет его, только пока
        персонаж сидит, и тем быстрее, чем добрее комната.
        """
        hp, most = bot.client.health()
        room = bot.room_id
        if self.eat(bot):
            return 1.0          # припас поднял здоровье: бежать никуда не надо
        if bot.room_id != room or bot.stopping() or not self.allowed(bot):
            return 2.0

        if not self.crying:
            # предупреждаем сразу, а не когда добежим: своим важно знать, что нас
            # не будет, а бежать через всё подземелье долго
            self.crying = True
            self.ready = None
            bot.say("иду лечиться: %d из %d" % (hp, most))
            self.tell(bot, "хилл")

        first = plan["first"]
        if str(bot.room_id) != str(first):
            bot.doing = "иду отдышаться, %d из %d" % (hp, most)
            if not travel.go_to(bot, first, chart):
                return 10.0
            return 2.0

        if not bot.client.resting:
            bot.doing = "жду подтверждения отдыха"
            bot.client.sit()
            bot.client.until(lambda: bot.client.resting, 2.0)
            if not bot.client.resting:
                return 2.0
            bot.say("сажусь отдыхать: %d из %d, лечит по %g в секунду"
                    % (hp, most, bot.client.healing))
        bot.doing = "лечусь, %d из %d" % (hp, most)
        # сидящему сервер сам о здоровье не рассказывает - спрашиваем сами
        bot.client.refresh_self()
        return 6.0

    def tell(self, bot, text):
        """Сказать в групповой чат - если разрешили и если есть кому слушать."""
        if not bot.human.chat:
            return
        if len(bot.client.in_group()) < MIN_SIZE:
            return
        bot.client.tell_group(text)
        bot.pump(0.1)

    def mates(self, bot):
        """(свои в этой комнате, свои по группе) - по id персонажей.

        Считаем только ботов: живой игрок в группе решает за себя, и ждать его
        можно до вечера, а нам надо идти.
        """
        ours = set(str(uid) for uid in (bot.shared.get("ours") or {}).values())
        group = (set(bot.client.in_group()) & ours) - {str(bot.client.uid)}
        here = {person_uid(oid) for oid, _, _ in bot.client.things("person")}
        return group & here, group

    def may_start(self, bot):
        """Нам ли начинать драку.

        Одиночка сам себе голова, а в группе первым бьёт лидер: так живые и
        играют - кто позвал, тот и ведёт. Нам достаточно согласиться, когда
        сервер спросит.

        Ждём столько, сколько понадобится: лезть вперёд лидера - последнее, что
        нужно в группе. Захочется иначе - есть настройка «лезть в драку первым»,
        но и тогда бросается один: остальных сервер позовёт сам.
        """
        order = bot.client.group_order()
        if len(order) < MIN_SIZE:
            # группы нет: драку затевает только тот, кто и ходит в одиночку
            return self.want() < MIN_SIZE
        if not self.options["lead"]:
            return bot.client.leads_group()
        # бросается первый по составу из своих, кто стоит в этой комнате: сервер
        # присылает состав в своём порядке. Живого игрока в очередь не берём - он
        # сам решает, когда начинать, и ждать его можно до вечера
        ours = set(str(uid) for uid in (bot.shared.get("ours") or {}).values())
        here = {person_uid(oid) for oid, _, _ in bot.client.things("person")}
        here.add(str(bot.client.uid))
        for uid in order:
            if uid in ours and uid in here:
                return uid == str(bot.client.uid)
        return True

    def eat(self, bot):
        """Съесть припас, если он есть: он поднимает здоровье разом.

        С полной сумкой бегать к входу и отсиживаться незачем - съел и снова в
        строю. Сумку разглядываем не каждый шаг: раз припас кончился, до новой
        комнаты его взяться неоткуда.
        """
        name = str(self.options["snack"] or "").strip()
        if not name or not self.hungry:
            return False
        room = bot.room_id
        try:
            _, snapshot = bot.client.request_player("INVENTORY_USABLE", timeout=2.0)
        except (ServerError, TimeoutError):
            return False
        if (snapshot.get("result") not in (None, 250, "250")
                or not isinstance(snapshot.get("items"), (list, tuple, dict, type(None)))):
            return False
        if bot.room_id != room or bot.stopping() or not self.allowed(bot):
            return False
        item = bot.client.find_item(name)
        if not item:
            self.hungry = False
            return False
        hp, most = bot.client.health()
        bot.say("ем «%s»: было %d из %d" % (name, hp, most))
        try:
            _, answer = bot.client.request_player("ITEMUSE", {"item_id": item}, timeout=2.0)
            result = answer.get("result")
        except (ServerError, TimeoutError):
            result = None
        if result not in (370, "370"):
            self.hungry = False
            bot.say("сервер не подтвердил, что «%s» съелся (ответ %s)" % (name, result))
        if bot.room_id != room or bot.stopping() or not self.allowed(bot):
            return False
        bot.client.refresh_self()
        return bot.client.full_health(self.options["hp_ready"])

    def together(self, bot):
        """Все ли из группы в этой комнате: драться и идти вглубь надо вместе.

        В драку сервер зовёт только тех, кто стоит в той же комнате, поэтому
        отставший останется без боя. Ждём, но не дольше wait_mates: товарищ мог
        и погибнуть, и остаться лечиться у входа.
        """
        here, group = self.mates(bot)
        if not group or here == group:
            self.alone = 0.0
            return True
        self.alone = self.alone or time.monotonic()
        return time.monotonic() - self.alone > float(self.options["wait_mates"] or 0)

    def band(self, bot):
        """Чем помечать пройденный поход: составом группы, а один - собой.

        Копия подземелья заводится на группу, поэтому и отметка общая для тех, кто
        в неё вошёл.
        """
        mates = sorted(bot.client.in_group())
        world = self.options["world"]
        group = bot.client.char.get("group")
        group_id = group.get("group_id") if isinstance(group, dict) else None
        if mates and group_id is not None:
            return world, "group", str(group_id)
        if mates:
            return world, "members", tuple(mates)
        return world, "solo", bot.login

    def at_boss(self, bot, plan):
        """Мы в комнате босса? Всё ценное падает с него, и бьют его вместе."""
        where = (plan.get("boss") or {}).get("room")
        return bool(where) and str(bot.room_id) == str(where)

    def beaten(self, bot, plan):
        """Босс мёртв? Либо видим его труп, либо своим уже сказали, что всё."""
        boss = (plan.get("boss") or {}).get("id")
        if boss and any(oid == boss for oid, _, _ in bot.client.things("exit")):
            self.party(bot).mark_beaten(self.band(bot))
            return True
        return self.party(bot).is_beaten(self.band(bot), since=self.since)

    def done(self, bot, chart, plan):
        """Босс повержен: поблагодарить своих и выйти, лечиться уже незачем.

        Наружу ведут две двери - труп босса на последнем этаже и выход в первой
        комнате. Идём в ту, что ближе: бежать через всё подземелье к боссу,
        когда стоишь у входа, глупо.
        """
        if not self.finished:
            self.finished = True
            bot.say("босса добили, выхожу")
            self.tell(bot, "спасибо")
        bot.doing = "выхожу из подземелья"

        boss = (plan.get("boss") or {}).get("id")
        for oid, _, cell in bot.client.things("exit"):
            if oid == boss or oid.startswith(WAY_OUT):
                travel.use_exit(bot, oid, cell, "наружу")
                return 3.0
        # рядом двери нет - она в первой комнате, туда и идём
        if not travel.go_to(bot, plan["first"], chart):
            return 10.0
        return 2.0

    def leave(self, bot, why, chart=None, plan=None):
        """Выйти наружу: выход стоит в первой комнате подземелья."""
        if why:
            bot.say(why)
        bot.doing = "иду на выход"
        for oid, _, cell in bot.client.things("exit"):
            if oid.startswith(WAY_OUT):
                travel.use_exit(bot, oid, cell, "наружу")
                return 5.0
        # выхода рядом нет - он в первой комнате, и дорогу туда знает карта.
        # Тыкаться в переходы наугад нельзя: так бот бродит по подземелью кругами
        if chart and plan and travel.go_to(bot, plan["first"], chart):
            return 2.0
        return 10.0

    # ---- уборка ------------------------------------------------------------

    def finish(self, bot):
        self.party(bot).gone(bot.login)
        if bot.client and bot.client.in_group():
            bot.client.leave_group()

    def reset(self, bot):
        self.party(bot).gone(bot.login)
        self.inside = False
        self.solo = 0.0
        self.alone = 0.0
        self.room = None
        self.ready = None
        self.settled = None
        self.crying = False
        self.asked = 0.0
        self.pending_invite = None
        self.invite_until = 0.0
        self.hungry = True
        self.finished = False
        self.skip.clear()
        self.said.clear()
