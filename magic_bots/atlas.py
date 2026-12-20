"""Карта мира: какая комната куда ведёт.

Сервер про переходы говорит скупо - в комнате приходит объект exit с именем
«На север», и всё. Куда он ведёт, известно только игровой базе, поэтому карту
снимают из неё один раз и кладут рядом с config.json:

    python main.py atlas --db ../magic_world/real_db.db

Здесь эту карту читают и ищут по ней дорогу: из любой комнаты в любую, а заодно
вход в подземелье. Без файла всё продолжает работать - просто дороги никто не
подскажет, и бот ходит наугад, как ходил.
"""
import json
import os
import threading
from collections import deque

ATLAS_FILE = "atlas.json"

_lock = threading.Lock()
_loaded = {}      # путь -> разобранная карта; читаем один раз на весь процесс


class Atlas:
    """Комнаты, переходы и входы в подземелья."""

    def __init__(self, data=None):
        data = data or {}
        self.rooms = data.get("rooms") or {}
        self.dungeons = data.get("dungeons") or {}

    def __bool__(self):
        return bool(self.rooms)

    # ---- комнаты -----------------------------------------------------------

    def room(self, room_id):
        return self.rooms.get(str(room_id)) or {}

    def name(self, room_id):
        return self.room(room_id).get("name") or str(room_id)

    def world(self, room_id):
        return self.room(room_id).get("world") or ""

    def find(self, name):
        """Комнаты, чьё имя совпадает или начинается с заданного."""
        wanted = str(name).strip().lower()
        exact = [int(number) for number, room in self.rooms.items()
                 if (room.get("name") or "").lower() == wanted]
        if exact:
            return sorted(exact)
        return sorted(int(number) for number, room in self.rooms.items()
                      if (room.get("name") or "").lower().startswith(wanted))

    # ---- дорога ------------------------------------------------------------

    def route(self, start, goal):
        """Переходы от start до goal: [{"from", "id", "to"}]. Нет дороги - None.

        Ходим только по своему миру: переходы наружу есть и у комнат инстанса, но
        войти в подземелье через них нельзя - туда пускает только вход.
        """
        start, goal = str(start), str(goal)
        if start == goal:
            return []
        if start not in self.rooms or goal not in self.rooms:
            return None
        world = self.rooms[start].get("world")
        seen = {start: None}
        queue = deque([start])
        while queue:
            here = queue.popleft()
            if here == goal:
                break
            for door in self.rooms[here].get("exits") or ():
                there = str(door.get("to"))
                if there in seen or there not in self.rooms:
                    continue
                if self.rooms[there].get("world") != world:
                    continue
                seen[there] = (here, door)
                queue.append(there)
        if goal not in seen:
            return None
        path, here = [], goal
        while seen[here]:
            came, door = seen[here]
            path.append({"from": int(came), "id": door.get("id"), "to": int(door.get("to")),
                         "at": tuple(door["at"]) if door.get("at") else None})
            here = came
        path.reverse()
        return path

    def door_to(self, room_id, to):
        """Переход из комнаты в соседнюю - id объекта, который надо тронуть."""
        for door in self.room(room_id).get("exits") or ():
            if int(door.get("to")) == int(to):
                return door
        return None

    # ---- подземелья --------------------------------------------------------

    def dungeon(self, key):
        """Подземелье по имени мира: откуда вход, куда попадаешь, из чего состоит."""
        return dict(self.dungeons.get(str(key)) or {})

    def gate(self, room_id, world=None):
        """Вход в инстанс, стоящий в этой комнате."""
        for one in self.room(room_id).get("gates") or ():
            if world is None or one.get("world") == world:
                return one
        return None


def load(path=ATLAS_FILE):
    """Карта из файла. Нет файла - пустая карта, и это не ошибка."""
    path = path or ATLAS_FILE
    with _lock:
        if path in _loaded:
            return _loaded[path]
        data = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as src:
                try:
                    data = json.load(src)
                except ValueError as exc:
                    raise ValueError("%s не читается: %s" % (path, exc))
        _loaded[path] = Atlas(data)
        return _loaded[path]


def forget(path=None):
    """Забыть прочитанное - карту переснимали."""
    with _lock:
        if path is None:
            _loaded.clear()
        else:
            _loaded.pop(path, None)
