"""Игровой клиент бота: вход, состояние мира, отправка игровых команд.

Порядок входа повторяет Client.login живого клиента:
HELLO -> LOGIN -> CHARLIST -> CHARSELECT. Версию сервер присылает сам, в HELLO,
и сверяет её живой клиент, а не сервер, поэтому боту хватает адреса из настроек:
куда указан, к тому и подключаемся.
"""
import json
import math
import random
import time
from collections import deque

from magic_bots import settings
from magic_bots.net import Connection

# Сервер умеет выкинуть персонажа из игры, не закрывая соединения: сокет жив,
# пакетов нет, и бот думает, что играет, хотя в игре его давно нет. Поэтому
# следим за тишиной: помолчал BEAT - дёргаем сервер запросом, помолчал SILENT -
# считаем связь потерянной и заходим заново
BEAT = 30.0
SILENT = 75.0

# ошибки, после которых пробовать снова незачем: такого аккаунта нет, пароль не
# тот, аккаунт забанен, персонажа не завели. Всё остальное - повод зайти заново
HOPELESS = ("AuthenticationFailed", "LoginFailed", "NoChars")
COORD_FIELDS = ("coords", "x", "y")


class ServerError(RuntimeError):
    """Сервер ответил ERROR вместо того, чего мы ждали.

    Ошибку он присылает отдельным пакетом, а не в ответе на запрос, поэтому без
    этого бот просто ждёт ответа до таймаута и заходит заново - и так без конца,
    хотя пускать его никто не собирается.
    """

    def __init__(self, kind, text=""):
        RuntimeError.__init__(self, text or kind)
        self.kind = kind
        self.hopeless = kind in HOPELESS


class Client:
    def __init__(self, login, password, host=None, port=None,
                 char_index=0, log=None):
        self.login_name = login
        self.password = password
        if not host or not port:
            saved_host, saved_port = settings.server()
            host, port = host or saved_host, port or saved_port
        self.host = host
        self.port = int(port)
        self.char_index = char_index
        self.log = log or (lambda *a: None)

        self.conn = None
        self._pending = deque()
        self._waiters = []
        self._sent_tags = {}
        self.uid = None
        self._selected_id = None
        self.char = {}
        self.stats = {}
        self.objects = {}      # id -> данные объекта комнаты
        self.cell = None       # своя клетка, приходит в GETCHARINFO
        self.color = None      # цвет команды в бою: свои и чужие различаются по нему
        self.room = {}
        self.room_pending = False
        self._room_target = None
        self.abilities = []
        self.situation = "normal"
        self.my_turn = False
        self.fight = False
        self.interact = 0      # чем кончилось последнее INTERACT
        self.interact_n = 0    # сколько ответов на INTERACT пришло: 0 - это «принято»,
                               # по самому значению «ответили» от «молчат» не отличить
        self.room_n = 0        # число полных снимков комнаты
        self.info_n = 0        # сколько раз присылали нас самих
        self.stats_n = 0       # сколько раз менялись очки: по ним видно, приняли ли удар
        self.pos_n = 0         # сколько раз сервер говорил, где мы стоим
        self.group = {}        # состав группы, каким его прислал сервер
        self.invited = None    # кто зовёт в группу: {"uid", "name"}
        self.team_fights = True   # ввязываться в драки товарищей по группе
        self.can_act = lambda: True
        self.resting = False   # сидим и лечимся
        self.heard = time.time()   # когда последний раз слышали сервер
        self.asked = 0.0           # когда сами его окликали
        self.items = []        # что в сумке из съедобного
        self.inventory = {}    # item_id -> предмет из полного инвентаря
        self.inventory_balances = {}
        self.place_left = 0.0  # сколько секунд осталось на расстановку
        self.round = 0         # какой у нас ход по счёту в этом бою
        self.turn_of = ""      # чей ход сейчас: id участника боя
        self.battle = ""       # в каком бою участвуем: по нему схватки и различают
        self.used = 0          # чем кончилось последнее ITEMUSE
        self.healing = 1.0     # сколько здоровья в секунду даёт отдых в этой комнате
        self.handlers = {}

    # ---- соединение и вход -------------------------------------------------

    def connect(self):
        self.conn = Connection(self.host, self.port)
        self._pending.clear()
        self._sent_tags.clear()
        self.room_pending = False
        self._room_target = None
        self.send("HELLO", {"caller": ""})
        hello = self.wait("HELLO")
        self.log("сервер версии %s" % hello.get("version"))

        # пароль уходит открытым текстом, MD5 в клиенте закомментирован
        self.send("LOGIN", {"login": self.login_name, "auth": self.password,
                            "errorHandler": "LoginErrorHandler",
                            "foo": str(random.random()), "rid": "", "cache": 0})
        self.wait("LOGIN")

        self.send("CHARLIST", {"errorHandler": "ErrorHandler"})
        chars = self.wait("CHARLIST").get("chars") or []
        if not chars:
            raise ServerError("NoChars", "на аккаунте нет персонажей")
        self.char = chars[min(self.char_index, len(chars) - 1)]
        self._selected_id = self.char["id"]
        self.uid = person_uid(self._selected_id)
        self.log("персонаж %s (%s), уровень %s" %
                 (self.char.get("name"), self.uid, (self.char.get("stats") or {}).get("level")))

        self.send("CHARSELECT", {"id": self._selected_id, "errorHandler": "CharSelectErrorHandler"})
        self.wait("CHARSELECT")
        return self.char

    @property
    def wire_uid(self):
        """Идентификатор для GETCHARINFO в формате CHARLIST."""
        return str(self._selected_id) if self._selected_id is not None else self.uid

    def send(self, kind, params=None, *, raw_data=None):
        packet = (self.conn.send(kind, params) if raw_data is None
                  else self.conn.send(kind, params, raw_data=raw_data))
        self._sent_tags[kind] = _packet_tag(packet)

    def wait(self, kind, timeout=15):
        """Ждёт пакет нужного типа, попутно обновляя состояние остальными."""
        _, data = self._wait_for((kind,), self._sent_tags.pop(kind, None), timeout)
        return data

    def send_player(self, kind, params=None, *, raw_data=None):
        """Отправить штатную команду с проверкой полей. Возвращает её тег."""
        from magic_bots.protocol import command_for

        payload = command_for(kind).payload(params, raw_data)
        if self.conn is None:
            raise ConnectionError("игровое соединение не открыто")
        if raw_data is None:
            self.send(kind, payload)
        else:
            self.send(kind, payload, raw_data=raw_data)
        return self._sent_tags.get(kind)

    def request_player(self, kind, params=None, *, timeout=15, raw_data=None):
        """Выполнить команду. Для парного ответа возвращает (тип, данные)."""
        from magic_bots.protocol import command_for

        command = command_for(kind)
        tag = self.send_player(kind, params, raw_data=raw_data)
        if command.replies:
            self._sent_tags.pop(kind, None)
            return self._wait_for(command.replies, tag, timeout, untagged=command.untagged)
        return None

    def wait_player_event(self, kind, timeout=15):
        """Дождаться входящего события, продолжая разбирать остальные пакеты."""
        from magic_bots.protocol import EVENTS

        if kind not in EVENTS:
            raise ValueError("неизвестное игровое событие: %s" % kind)
        _, data = self._wait_for((kind,), None, timeout, handle_error=False)
        return data

    def _wait_for(self, kinds, tag, timeout, *, handle_error=True, untagged=None):
        request = {"kinds": kinds, "tag": tag, "reply": None,
                   "handle_error": handle_error, "untagged": untagged}
        self._waiters.append(request)
        try:
            deadline = time.monotonic() + timeout
            while request["reply"] is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("сервер не прислал %s" % " / ".join(kinds))
                self._receive(min(remaining, 1), request)
            name, data = request["reply"]
            if name == "ERROR" and handle_error:
                raise ServerError(str(data.get("error") or "ERROR"), str(data.get("text") or ""))
            return name, data
        finally:
            self._waiters.pop()

    def _receive(self, timeout, request=None):
        if not self._pending:
            self._pending.extend(self.conn.poll(timeout=timeout))
        while self._pending:
            name, data = self._pending.popleft()
            # Обработчики могут читать дальше, поэтому сохраняем ответы до их вызова.
            candidates = [
                waiter for waiter in reversed(self._waiters)
                if waiter["reply"] is None and (name in waiter["kinds"]
                                                or (name == "ERROR" and waiter["handle_error"]))
            ]
            tag = _packet_tag(data)
            matched = next((waiter for waiter in candidates if tag is not None and waiter["tag"] == tag), None)
            if matched is None:
                matched = next((
                    waiter for waiter in candidates
                    if waiter["tag"] is None
                    or (tag is None and (waiter["untagged"] is None or name in waiter["untagged"]))
                ), None)
            if matched is not None:
                matched["reply"] = (name, data)
            self.absorb(name, data)
            if request is not None and request["reply"] is not None:
                return

    def pump(self, seconds=0.5):
        """Разбирает всё, что пришло за отведённое время."""
        deadline = time.time() + seconds
        while True:
            self._receive(0.25)
            self.listen()
            if time.time() >= deadline:
                return

    def until(self, done, seconds, tick=0.15):
        """Качать пакеты, пока не случится нужное. Отдаёт, дождались ли.

        Слепая пауза стоит ровно столько, сколько в ней написано, даже если сервер
        ответил сразу; здесь срок - только потолок.
        """
        deadline = time.time() + seconds
        while True:
            if done():
                return True
            self._receive(tick)
            self.listen()
            if done():
                return True
            if time.time() >= deadline:
                return False

    def listen(self):
        """Проверить, отвечает ли ещё сервер.

        Пакеты он шлёт нечасто, поэтому молчание само по себе ни о чём не
        говорит - надо окликнуть. Не ответил и на оклик - значит нас уже нет в
        игре, и дальше сидеть в этом соединении незачем.
        """
        now = time.time()
        quiet = now - self.heard
        if quiet > SILENT:
            raise ConnectionError("сервер молчит %d сек" % quiet)
        if quiet > BEAT and now - self.asked > BEAT and self.uid:
            self.asked = now
            self.send("GETCHARINFO", {"id": self.wire_uid})

    # ---- состояние ---------------------------------------------------------

    def on(self, kind, func):
        self.handlers.setdefault(kind, []).append(func)

    def absorb(self, kind, data):
        self.heard = time.time()
        if kind == "PING":
            self.send("PONG", {"time": data["time"]} if "time" in data else {})
        elif kind in ("GETROOM", "GETROOMOBJECTS"):
            partial = kind == "GETROOMOBJECTS"
            if self.remember_room(data, partial=partial) and not partial:
                self.room_n += 1
        elif kind in ("OBJARRIVE", "OBJAPPEAR"):
            self.remember_object(data)
        elif kind == "OBJMOVE":
            # чужой шаг: без этого мы бьём по клетке, где противника уже нет,
            # и сервер отвечает "цели нет"
            obj = self.objects.get(self._object_key(data.get("obj_id") or data.get("id")))
            cell = self.cell_of(data.get("finish"))
            if obj is not None and cell is not None:
                obj["coords"] = {"x": cell[0], "y": cell[1]}
        elif kind == "OBJABILITY":
            # чем кончился чей-то удар: сервер присылает свежие характеристики всех,
            # кого он задел. Без этого здоровье врагов и свои очки остаются старыми
            self.absorb_stats(data)
        elif kind == "OBJLEAVE":
            self.objects.pop(self._object_key(data.get("obj_id") or data.get("id")), None)
        elif kind == "OBJSTATS":
            self.update_object_stats(data.get("id"), data.get("stats"))
        elif kind == "CHANGEROOM":
            # нас перенесли - в бой, на арену или обратно. Живой клиент в этот
            # момент запрашивает комнату заново, иначе поле и противники остаются
            # старыми
            self.room = {}
            self.room_pending = True
            self._room_target = _room_id(data.get("room_id"))
            self.objects = {}
            self.cell = None
            for key in COORD_FIELDS:
                self.char.pop(key, None)
            self.my_turn, self.turn_of = False, ""
            self.battle, self.place_left = "", 0.0
            self.send("GETROOM", {})
            # и состояние боя: об открывшейся расстановке сервер сам не говорит -
            # в мировом бою нет ни STARTPLACEMENT, ни чего-то похожего, статус
            # виден только в ответе на этот запрос. Не спросишь - простоишь все
            # тридцать секунд расстановки столбом
            self.send("GETBATTLEINFO", {})
        elif kind == "STARTPLACEMENT":
            # цвет команды приходит только здесь, по нему и отличаем своих
            if data.get("color"):
                self.color = data["color"]
        elif kind == "STARTFIGHT":
            self._start_battle()
            self.my_turn = False
            self.round = 0
            self.place_left = 0.0
            if data.get("color"):
                self.color = data["color"]
            self.send("GETROOM", {})
        elif kind == "ENDFIGHT":
            self._end_battle()
            # бой кончился, а в списке объектов ещё стоят его противники: они из
            # боевой комнаты, и в мирной их нет. Не спросить комнату заново -
            # и бот будет ломиться в тех, кого уже не существует
            self.objects = {}
            self.send("GETROOM", {})
        elif kind == "CHARROUND":
            # свой ход клиент открывает подтверждением, иначе сервер не принимает
            # ни шаги, ни удары - молча их отбрасывает
            self.my_turn = True
            self.round += 1        # сколько кругов уже отыграли
            if self.can_act():
                self.send("CHARREADY", {})
        elif kind == "MOBROUND":
            # приходит всем при каждой смене хода, и в id сказано, чей он теперь
            self.my_turn = False
            self.turn_of = str(data.get("id") or "")
        elif kind == "TURNFINISH" and data.get("result") in (200, "200"):
            self.my_turn = False
        elif kind == "GETSPELLBOOK":
            # в боевой комнате сервер отдаёт книгу пустой, а способности никуда
            # не делись: пустым ответом прежний список не затираем
            rows = data.get("abilities") or data.get("spells") or []
            if rows:
                self.abilities = rows
        elif kind == "GETCHARINFO":
            self.remember_self(data.get("char", {}))
        elif kind == "GROUPINFO":
            self.remember_group(data)
        elif kind in ("INVENTORY", "INVENTORY_USABLE", "INVENTORY_ITEM_ADD"):
            self.remember_inventory(kind, data)
        elif kind == "ITEMUSE":
            # 370 - съели, 371 - так нельзя, 372 - нет такой вещи
            result = _number(data.get("result"))
            if result is not None:
                self.used = result
        elif kind == "CHARREST" and data.get("result") in (None, 0, "0", 340, "340"):
            # сели отдыхать; заодно сервер говорит, насколько быстро лечит эта
            # комната - в разных местах отдых идёт по-разному
            self.resting = True
            rate = _number(data.get("healingrate"), float)
            if rate is not None and rate >= 0:
                self.healing = rate
        elif kind == "CHARSTAND" and data.get("result") in (None, 0, "0", 350, "350"):
            self.resting = False
        elif kind == "STATSSET":
            stats = data.get("stats")
            if isinstance(stats, dict) and stats:
                self.stats.update(stats)
                self.stats_n += 1
        elif kind == "GROUPFIGHTCONFIRMSHOW":
            # товарищ по группе полез в драку: соглашаться надо сразу, иначе
            # через пару секунд сервер ответит за нас «нет», и он будет драться один
            if self.team_fights and data.get("battle_id") and self.can_act():
                self.send("GROUPFIGHTCONFIRMANSWER",
                          {"battle_id": data.get("battle_id"), "answer": "yes"})
        elif kind == "JOINCONFIRMSHOW":
            # зовут в группу; ответить нужно самому - окно за нас никто не закроет
            uid = person_uid(data.get("id"))
            if uid is not None:
                self.invited = {"uid": uid, "name": data.get("name") or ""}
        elif kind == "LEAVEGROUP" and data.get("result") in (None, 0, "0"):
            self.group = {}
        elif kind == "GETBATTLEINFO":
            self.remember_battle(data)
        elif kind == "INTERACT":
            # 161 - стоим слишком далеко, 162 - объекта нет или он неприкасаем.
            # Без этого бот тычет в переход и не понимает, почему ничего не вышло
            result = _number(data.get("result"))
            if result is not None:
                self.interact = result
                self.interact_n += 1
        elif kind == "CHARPOSITION" and not self.room_pending:
            # где мы стоим на самом деле; в бою данные персонажа отстают
            cell = self.cell_of(data)
            if cell is not None:
                self.cell = cell
                self.pos_n += 1
        elif kind == "CHARSTOP" and not self.room_pending and data.get("result") in (151, "151"):
            self.send("CHARPOSITION", {})
        elif kind == "CHARMOVE" and not self.room_pending and (
            not data.get("obj_id") or self._is_self(data["obj_id"])
        ):
            result = _number(data.get("result", 0))
            if result == 141:
                # сервер держит нас в другой клетке - спросим, в какой именно
                self.send("CHARPOSITION", {})
            elif result in (0, 140):
                cell = self.cell_of(data.get("finish"))
                if cell is not None:
                    self.cell = cell

        for func in tuple(self.handlers.get(kind, ())):
            try:
                func(data)
            except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as error:
                self.log("обработчик %s: %s" % (kind, type(error).__name__))

    def absorb_stats(self, node):
        """Разобрать характеристики, разложенные по вложенным спискам удара."""
        if isinstance(node, dict):
            self.update_object_stats(node.get("id"), node.get("stats"))
            for value in node.values():
                self.absorb_stats(value)
        elif isinstance(node, list):
            for value in node:
                self.absorb_stats(value)

    def update_object_stats(self, oid, stats):
        if not isinstance(stats, dict) or not stats:
            return
        if self._is_self(oid):
            self.stats.update(stats)
        obj = self.objects.get(self._object_key(oid))
        if obj is not None:
            if not isinstance(obj.get("stats"), dict):
                obj["stats"] = {}
            obj["stats"].update(stats)

    def remember_self(self, char):
        if not isinstance(char, dict):
            return
        oid = char.get("id")
        if self.uid is not None and oid is not None and not self._is_self(oid):
            return
        self.info_n += 1
        stats = char.get("stats")
        if isinstance(stats, dict):
            self.stats.update(stats)
        else:
            char = {key: value for key, value in char.items() if key != "stats"}
        if self.room_pending:
            char = {key: value for key, value in char.items() if key not in COORD_FIELDS}
        self.char.update(char)
        if char.get("color"):
            self.color = char["color"]
        # После первого снимка актуальную клетку даёт CHARPOSITION.
        if self.cell is None and not self.room_pending:
            self.cell = self.cell_of(char)

    def remember_group(self, data):
        rows = data.get("members")
        if not isinstance(rows, (list, tuple)):
            return
        members = list(dict.fromkeys(
            uid for row in rows if isinstance(row, dict)
            if (uid := person_uid(row.get("id"))) is not None
        ))
        if rows and not members:
            return
        leader = person_uid(data.get("leader")) or self.group.get("leader")
        self.group = {"leader": leader if leader in members else None, "members": members}

    def _start_battle(self):
        self.fight, self.situation, self.resting = True, "fight", False

    def _end_battle(self):
        self.fight, self.situation, self.my_turn = False, "normal", False
        self.battle, self.turn_of, self.place_left = "", "", 0.0

    def remember_battle(self, data):
        room_id = _room_id(data.get("room_id"))
        current = self._room_target or _room_id(self.room.get("room_id"))
        if current is not None and room_id is not None and room_id != current:
            return
        if data.get("battle_id"):
            self.battle = str(data["battle_id"])
        status = data.get("status")
        if status in ("fight", "placement"):
            self._start_battle()
        if status == "placement":
            self.place_left = max(0, _number(data.get("place_timeout"), float) or 0)
        elif status == "fight":
            self.place_left = 0.0

    def remember_room(self, data, *, partial=False):
        room = data.get("room", data)
        if not isinstance(room, dict) or not any(key in room for key in ("room_id", "map", "name", "objects")):
            return False
        rows = room.get("objects", data.get("objects"))
        if rows is None and not partial:
            rows = []
        if not isinstance(rows, (dict, list, tuple)):
            return False
        room_id = _room_id(room.get("room_id"))
        if self._room_target is not None and room_id is not None and room_id != self._room_target:
            return False
        if partial and (room_id is None or room_id == _room_id(self.room.get("room_id"))):
            # В сокращённом снимке сервер посылает только динамические объекты.
            self.room = {**self.room, **room}
            self.objects = {oid: obj for oid, obj in self.objects.items()
                            if obj.get("static") in (1, "1")}
        else:
            self.room = room
            self.objects = {}
        entries = rows.items() if isinstance(rows, dict) else ((None, row) for row in rows)
        for key, row in entries:
            self.remember_object(row, fallback_id=key)
        if partial:
            self.room = {**self.room, "objects": list(self.objects.values())}
        else:
            self.room_pending = False
            if room_id is not None:
                self._room_target = None
            if room.get("mode") == "battle":
                self._start_battle()
            elif room.get("mode") == "normal":
                self._end_battle()
        return True

    def remember_object(self, row, *, fallback_id=None):
        if not isinstance(row, dict):
            return
        oid = row.get("id") or row.get("obj_id") or fallback_id
        if isinstance(oid, (str, int)) and not isinstance(oid, bool) and oid != "":
            self.objects[self._object_key(oid)] = row

    def _object_key(self, oid):
        if oid is None:
            return None
        key = str(oid)
        if key in self.objects:
            return key
        alternate = person_uid(key) if key.startswith("person-") else "person-" + key
        return alternate if alternate in self.objects else key

    # ---- координаты --------------------------------------------------------

    @staticmethod
    def cell_of(obj):
        """Координаты объекта. Сервер кладёт их то плоско, то в coords."""
        if not isinstance(obj, dict):
            return None
        for view in (obj.get("coords"), obj):
            if isinstance(view, dict):
                x, y = _number(view.get("x")), _number(view.get("y"))
                if x is not None and y is not None:
                    return x, y
        return None

    def _is_self(self, oid):
        return self.uid is not None and person_uid(oid) == self.uid

    def me(self):
        return self.objects.get(str(self.uid)) or self.objects.get("person-%s" % self.uid) or self.char

    def my_cell(self):
        if self.room_pending:
            return None
        return self.cell or self.cell_of(self.me())

    def turn_name(self):
        """Кто сейчас ходит: своё имя, имя моба или пусто, если неизвестно."""
        if self.my_turn:
            return "я"
        who = self.turn_of
        if not who:
            return ""
        if self._is_self(who):
            return "я"
        obj = self.objects.get(who) or self.objects.get(who.partition("-")[2])
        return (obj or {}).get("name") or who

    def foes(self):
        """Живые противники: имя и здоровье.

        Своих отличаем по цвету команды - он приходит перед боем. Духи и тотемы
        тоже приходят мобами, но с нашим цветом, и в противники не годятся.
        """
        out = []
        for _, obj, _ in self.things("mob"):
            if self.color and obj.get("color") == self.color:
                continue
            stats = obj.get("stats")
            stats = stats if isinstance(stats, dict) else {}
            hp = _number(stats.get("hp"))
            if hp is not None and hp <= 0:
                continue
            out.append({"name": obj.get("name") or "моб",
                        "hp": hp,
                        "max_hp": _number(stats.get("max_hp")) or None})
        return out

    def things(self, *kinds):
        """Объекты комнаты нужного рода: [(id, данные, клетка)].

        obj_class у сервера такой: mob, person, npc, exit, activeobject,
        tilesprite, landscape. Без kinds отдаём всё, у чего есть координаты.

        Себя в списке нет и быть не может: своих координат сервер в комнате не
        присылает, они приходят отдельно в GETCHARINFO.
        """
        out = []
        for oid, obj in self.objects.items():
            if self._is_self(oid):
                continue
            if kinds and obj.get("obj_class") not in kinds:
                continue
            cell = self.cell_of(obj)
            if cell:
                out.append((oid, obj, cell))
        return out

    def busy_cells(self, *kinds):
        """Клетки, занятые кем-то живым: сквозь них не пройти и не выстрелить."""
        return {cell for _, _, cell in self.things(*(kinds or ("person", "mob", "npc")))}

    def ask_room(self, seconds=1.5):
        """Спросить комнату и дождаться ответа: по старым объектам ходить нельзя."""
        mark = self.room_n
        self.send("GETROOM", {})
        return self.until(lambda: self.room_n != mark, seconds)

    def refresh_self(self):
        """Свои координаты и очки спрашиваем отдельно - в комнате нас нет.

        В бою данные персонажа отстают от настоящего положения, поэтому клетку
        уточняем отдельным запросом - живой клиент делает так же.
        """
        mark = self.info_n
        self.send("GETCHARINFO", {"id": self.wire_uid})
        self.send("CHARPOSITION", {})
        self.until(lambda: self.info_n != mark, 1.5)
        return self.my_cell()

    # ---- игровые команды ---------------------------------------------------

    def move(self, start, finish, path):
        self.send("CHARMOVE", {"start": {"x": start[0], "y": start[1]},
                               "finish": {"x": finish[0], "y": finish[1]},
                               "path": path})

    def stop(self, cell):
        """Сказать серверу, что дошли и стоим.

        Пока персонаж считается идущим, он ничего не может: живой клиент шлёт это
        сам, добравшись до конца пути, и только после этого срабатывают
        взаимодействия - разговор с торговцем, переход в другую локацию.
        """
        self.send("CHARSTOP", {"finish": {"x": cell[0], "y": cell[1]}})
        self.cell = cell

    def use_ability(self, ability_id, cell, slot_id=None, item_id=None):
        request = {"ability_id": ability_id, "coords": {"x": cell[0], "y": cell[1]}}
        if item_id is not None:
            request["item_id"] = item_id
        elif slot_id is not None:
            request["slot_id"] = slot_id
        self.send("CHARABILITY", request)

    def finish_turn(self):
        self.send("TURNFINISH", {})
        self.my_turn = False

    def ready(self):
        self.send("CHARREADY", {})

    def place(self, cell):
        self.send("CHARPLACE", {"coords": {"x": cell[0], "y": cell[1]}})

    def place_finish(self):
        self.send("PLACEFINISH", {})

    def retreat(self):
        self.send("CHARRETREAT", {})

    # ---- отдых -------------------------------------------------------------

    def sit(self):
        """Сесть отдыхать: без этого здоровье само не прибывает.

        Сервер начисляет его, только пока персонаж сидит, и тем быстрее, чем
        добрее комната - скорость приходит в ответе.
        """
        self.send("CHARREST", {})

    def stand(self):
        """Встать: сидя ни ходить, ни драться."""
        if self.resting:
            self.send("CHARSTAND", {})
            self.resting = False

    def remember_inventory(self, kind, data):
        if data.get("result") not in (None, 250, "250"):
            return
        rows = data.get("items")
        if rows is None:
            rows = []
        if isinstance(rows, dict):
            rows = list(rows.values())
        if not isinstance(rows, (list, tuple)):
            return
        items = [row for row in rows if isinstance(row, dict)]
        if kind == "INVENTORY_USABLE":
            self.items = items
            return

        updated = {str(row["item_id"]): row for row in items
                   if isinstance(row.get("item_id"), (str, int)) and row["item_id"] != ""}
        if kind == "INVENTORY":
            self.inventory = updated
        else:
            self.inventory.update(updated)
        self.inventory_balances.update({key: data[key] for key in ("money", "honour", "real")
                                        if key in data})

    def ask_items(self):
        """Спросить, что в сумке годится в дело: зелья, еда, свитки."""
        self.send("INVENTORY_USABLE", {})

    def find_item(self, name):
        """Вещь по имени: её номер или None. Имя сверяем как есть, без учёта регистра."""
        wanted = str(name or "").strip().lower()
        if not wanted:
            return None
        for row in self.items:
            if str(row.get("name") or "").strip().lower() == wanted:
                return row.get("item_id")
        return None

    def use_item(self, item_id):
        """Съесть или применить вещь. Итог придёт в ITEMUSE, а статы - в STATSSET."""
        self.used = 0
        self.send("ITEMUSE", {"item_id": item_id})

    def health(self):
        """(здоровье, сколько всего). Без ответа сервера - (0, 0)."""
        stats = self.stats or {}
        return _number(stats.get("hp")) or 0, _number(stats.get("max_hp")) or 0

    def full_health(self, share=100):
        """Хватает ли здоровья: доля от полного, в процентах.

        Ноль и меньше значит «сойдёт любое»: так порог и выключают.
        """
        hp, most = self.health()
        share = 100 if share is None else int(share)
        if not most or share <= 0:
            return True          # сервер ещё не сказал - не держим бота на месте
        return hp * 100 >= most * share

    # ---- группа ------------------------------------------------------------

    def invite(self, uid):
        """Позвать в группу. Приглашённому сервер покажет окно с вопросом."""
        self.send("INVITEGROUP", {"id": "person-%s" % uid})

    def answer_invite(self, uid, yes=True):
        """Ответить на приглашение того, кто позвал."""
        self.send("JOINCONFIRMANSWER", {"id": "person-%s" % uid,
                                        "answer": "yes" if yes else "no"})
        self.invited = None

    def ask_group(self):
        self.send("GETGROUPINFO", {})

    def tell_group(self, text):
        """Написать в групповой чат. Канал сервер берёт из имени запроса.

        Часто писать нельзя: сервер режет флуд - на пятом уровне не чаще раза в
        четыре секунды, на первом и вовсе раз в минуту.
        """
        self.send("CHATMESSAGEGROUP", {"text": text})

    def leave_group(self):
        self.send("LEAVEGROUP", {})
        self.group = {}

    def in_group(self):
        return [uid for uid in (self.group.get("members") or ()) if uid]

    def leads_group(self):
        return bool(self.group.get("leader")) and self.group["leader"] == self.uid

    def group_order(self):
        """Состав по порядку: сперва лидер, потом остальные, как прислал сервер."""
        leader = self.group.get("leader")
        mates = [uid for uid in (self.group.get("members") or ()) if uid]
        if leader and leader in mates:
            return [leader] + [uid for uid in mates if uid != leader]
        return mates

    def close(self):
        if self.conn:
            self.conn.close()


def _packet_tag(packet):
    tag = packet.get("tag") if isinstance(packet, dict) else None
    return str(tag) if tag is not None and tag != "" else None


def _room_id(value):
    return str(value) if type(value) in (str, int) and value != "" else None


def _number(value, parse=int):
    if isinstance(value, bool):
        return None
    try:
        number = parse(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if parse is int or math.isfinite(number) else None


def person_uid(name):
    """Идентификатор персонажа без префикса person-."""
    if not isinstance(name, (str, int)) or isinstance(name, bool) or name == "":
        return None
    identifier = str(name)
    if identifier.startswith("person-"):
        identifier = identifier.split("-", 1)[1]
    return identifier or None


def packet_log_data(data):
    if isinstance(data, dict) and isinstance(data.get("raw_data"), bytes):
        return {**data, "raw_data": "<%d байт>" % len(data["raw_data"])}
    return data


def dump(data, limit=400):
    text = json.dumps(packet_log_data(data), ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…"
