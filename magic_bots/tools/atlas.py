"""Выгрузка карты мира из игровой базы в atlas.json.

Куда ведёт переход, сервер не говорит: в комнате приходит только объект exit с
именем вроде «На север». Зато это знает база самой игры - в room_objects у
перехода есть dest_id. Значит карту можно снять один раз и положить рядом с
config.json, а боты будут ходить по ней, не блуждая наугад.

    python main.py atlas --db ../magic_world/real_db.db

Берём три вещи: комнаты, переходы между ними и входы в инстансы - подземелья,
арены, поля боя. Мобы, декорации и прочее не нужны: их бот видит и так.
"""
import argparse
import json
import os
import sqlite3

DEFAULT_DB = os.path.join("..", "magic_world", "real_db.db")

# как сервер зовёт объект в комнате: класс Room::Exit приходит как exit-<номер>,
# Room::InstanceEntrance - как instanceentrance-<номер>. Это и есть id для INTERACT
EXITS = ("Room::Exit",)
# стражи подземелья: пока живы - мобы, а убьют - на их месте открывается проход.
# Труп последнего, босса, выбрасывает наружу, и по нему видно, что поход кончился
GUARDS = {"Room::DungeonIncubator": "guard", "Room::DungeonBossIncubator": "boss"}
GATES = {
    "Room::InstanceEntrance": "any",     # можно и одному, и группой
    "Room::SoloInstanceEntrance": "solo",
    "Room::GroupInstanceEntrance": "group",
}


def view_id(cls, object_id):
    """Имя объекта так, как его видит клиент: Room::Exit 17011 -> exit-17011."""
    return "%s-%s" % (cls.split("::", 1)[-1].lower(), object_id)


def coords_of(attributes):
    data = json.loads(attributes or "{}")
    spot = data.get("coords") or {}
    if "x" not in spot or "y" not in spot:
        return None, data
    return [int(spot["x"]), int(spot["y"])], data


def collect(path):
    """Карта из базы: комнаты, переходы, входы в инстансы."""
    db = sqlite3.connect(path)
    rooms = {}
    for room_id, name, zone, world in db.execute(
            "select room_id, name, zone_id, world_id from rooms order by room_id"):
        rooms[str(room_id)] = {"name": name or str(room_id), "world": world,
                               "zone": zone or "", "exits": [], "gates": [],
                               "guards": []}

    known = set(EXITS) | set(GATES) | set(GUARDS)
    rows = db.execute("select object_id, room_id, dest_id, class, attributes from room_objects "
                      "where class in (%s) order by room_id, object_id"
                      % ",".join("?" * len(known)), sorted(known))
    for object_id, room_id, dest_id, cls, attributes in rows:
        room = rooms.get(str(room_id))
        if room is None:
            continue        # объект от удалённой комнаты, такое в базе встречается
        at, data = coords_of(attributes)
        if cls in GUARDS:
            # у стража свой вид объекта: incubator-<номер>, что живой, что мёртвый
            room.setdefault("guards", []).append(
                {"id": "incubator-%s" % object_id, "kind": GUARDS[cls], "at": at,
                 "to": int(dest_id) if dest_id else None})
            continue
        if cls in EXITS:
            # dest_id держат и колонкой, и внутри attributes - берём что есть
            to = dest_id or (data.get("dest") or {}).get("room_id")
            if not to:
                continue    # переход в никуда: чаще всего недоделанная комната
            room["exits"].append({"id": view_id(cls, object_id), "to": int(to), "at": at})
            continue
        inside = data.get("instance") or {}
        if not inside.get("room_id"):
            continue
        room["gates"].append({"id": view_id(cls, object_id), "to": int(inside["room_id"]),
                              "world": inside.get("world_id") or "", "at": at,
                              "who": GATES[cls]})
    db.close()
    return rooms


def dungeons(rooms):
    """Подземелья: откуда вход, куда попадаешь, из каких комнат состоят."""
    out = {}
    for room_id, room in rooms.items():
        for gate in room["gates"]:
            world = gate["world"]
            if not world:
                continue
            inside = sorted((int(number) for number, one in rooms.items()
                             if one["world"] == world), key=int)
            boss = None
            for number in inside:
                for one in rooms[str(number)]["guards"]:
                    if one["kind"] == "boss":
                        boss = {"room": number, "id": one["id"]}
            out[world] = {"from": int(room_id), "gate": gate["id"], "who": gate["who"],
                          "first": gate["to"], "rooms": inside, "boss": boss,
                          "name": rooms.get(str(gate["to"]), {}).get("name", world)}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="main.py atlas",
                                 description="карта мира из игровой базы в atlas.json")
    ap.add_argument("--db", default=DEFAULT_DB, help="файл базы игры (real_db.db)")
    ap.add_argument("--out", default="atlas.json", help="куда положить карту")
    args = ap.parse_args(argv)

    if not os.path.exists(args.db):
        raise SystemExit("базы нет: %s" % args.db)

    rooms = collect(args.db)
    atlas = {"rooms": rooms, "dungeons": dungeons(rooms)}
    with open(args.out, "w", encoding="utf-8") as out:
        json.dump(atlas, out, ensure_ascii=False, indent=1, sort_keys=True)
        out.write("\n")

    doors = sum(len(room["exits"]) for room in rooms.values())
    print("комнат %d, переходов %d, входов в инстансы %d, стражей %d -> %s"
          % (len(rooms), doors, sum(len(room["gates"]) for room in rooms.values()),
             sum(len(room["guards"]) for room in rooms.values()), args.out))
    for world, one in sorted(atlas["dungeons"].items()):
        print("  %-22s из комнаты %-5s %s, комнат %d"
              % (world, one["from"], one["gate"], len(one["rooms"])))


if __name__ == "__main__":
    main()
