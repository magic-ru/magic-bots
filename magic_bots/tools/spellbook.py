"""Запасная книга заклинаний из выгрузки серверной базы.

В боевой комнате сервер отдаёт GETSPELLBOOK пустым, а без списка способностей
бот не знает ни их дальности, ни цены. Обычно книгу снимают в мирной комнате,
но если бот запустился прямо в бою, брать её неоткуда - тогда собираем из
real_db.db, где лежат и сами способности, и привязка к классам.

Класс, расу и уровень не задаём руками: заходим на аккаунт и спрашиваем сервер,
поэтому один и тот же запуск годится для ботов любого уровня.

    python spellbook.py --all
    python spellbook.py --login test3
"""
import argparse
import json
import os
import sqlite3

from magic_bots import accounts
from magic_bots.client import Client

SPELLS_DIR = "spells"

# расовая способность к классу не привязана и в class_abilities её нет:
# у каждой расы своя, номера взяты из CharacterCreate.raceAbilities
RACE_ABILITY = {"human": 1197, "cat": 1194, "necromonger": 1196, "devolar": 1195}


def known_abilities(db):
    conn = sqlite3.connect(db)
    known = {}
    for ability_id, name, attributes in conn.execute(
            "select ability_id, name, attributes from abilities"):
        try:
            data = json.loads(attributes or "{}")
        except ValueError:
            data = {}
        data.setdefault("name", name)
        data["ability_id"] = str(ability_id)
        known[str(ability_id)] = data
    return conn, known


def collect(db, char_class, level, race):
    conn, known = known_abilities(db)
    out = []
    race_ability = RACE_ABILITY.get(race)
    if race_ability and str(race_ability) in known:
        out.append(dict(known[str(race_ability)]))

    query = "select ability_id, req_level, attributes from class_abilities where char_class = ?"
    for ability_id, req_level, attributes in conn.execute(query, (char_class,)):
        if int(req_level or 0) > level:
            continue
        ability = dict(known.get(str(ability_id)) or {})
        if not ability:
            continue
        try:
            extra = json.loads(attributes or "{}")
        except ValueError:
            extra = {}
        if "slot" in extra:
            ability["slot_id"] = extra["slot"]
        out.append(ability)
    conn.close()
    return out


def save(login, rows):
    os.makedirs(SPELLS_DIR, exist_ok=True)
    path = os.path.join(SPELLS_DIR, "%s.json" % login)
    with open(path, "w", encoding="utf-8") as out:
        json.dump(rows, out, ensure_ascii=False)
    return path


def ask_server(login, password):
    """Кто этот персонаж: класс, раса, уровень. Спрашиваем сам сервер."""
    client = Client(login, password, log=lambda *a: None)
    try:
        char = client.connect()
        stats = char.get("stats") or {}
        return char.get("class"), char.get("race"), int(stats.get("level") or 1)
    finally:
        client.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="запасная книга заклинаний")
    ap.add_argument("--db", default="../magic_world/real_db.db")
    ap.add_argument("--login", help="один аккаунт вместо всего списка")
    ap.add_argument("--all", action="store_true", help="все из accounts.txt")
    args = ap.parse_args(argv)

    if args.login:
        pairs = [(args.login, accounts.password_for(args.login))]
    elif args.all:
        pairs = accounts.load()
    else:
        raise SystemExit("нужен --login или --all")
    if not pairs:
        raise SystemExit("список аккаунтов пуст, заполните accounts.txt")

    for login, password in pairs:
        try:
            char_class, race, level = ask_server(login, password)
        except Exception as exc:
            print("%-8s не вышло спросить сервер: %s" % (login, exc))
            continue
        rows = collect(args.db, char_class, level, race)
        path = save(login, rows)
        hitting = [r for r in rows if (r.get("aim") or {}).get("max_distance")]
        print("%-8s %-10s %-11s уровень %-2s -> способностей %2d, бьющих %2d, %s" %
              (login, char_class, race, level, len(rows), len(hitting), path))


if __name__ == "__main__":
    main()
