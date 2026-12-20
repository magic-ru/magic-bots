"""Создание персонажей для ботов.

Аккаунты берутся из accounts.txt. Имена и классы задаются ключами, иначе классы
раздаются по кругу, а имя строится из логина - так можно завести хоть десяток
ботов под любой уровень, ничего не правя в коде.

Порядок важен и повторяет живой клиент. При создании сервер всегда выдаёт духа
и класс воина, что бы ни прислали: настоящие раса с классом выбираются уже в
игре, кнопкой "пропустить обучение". Она сама на сервер ничего не шлёт, а
открывает панель создания, откуда уходит CUSTOMIZE - и он срабатывает, только
пока обучение не пройдено, то есть сразу после создания. Следом клиент шлёт
SEARCHPERSON, повторяем и это.

    python create_chars.py                                   что есть на аккаунтах
    python create_chars.py --create --names Леонардо,Рафаэль
    python create_chars.py --force                           пересоздать всех
"""
import argparse
import json
import random
import time

from magic_bots.tools import looks
from magic_bots import accounts, settings
from magic_bots.net import Connection


def dial():
    """Соединение с тем сервером, что записан в config.json."""
    return Connection(*settings.server())


def talk(conn, kind, params, want=None, tries=30):
    conn.send(kind, params)
    for _ in range(tries):
        for name, data in conn.poll(timeout=1):
            if name == (want or kind):
                return data
    return None


def drain(conn, seconds=2.0):
    """Дослушать хвост: после входа в игру сервер сыплет чатом и статусами."""
    end = time.time() + seconds
    while time.time() < end:
        conn.poll(timeout=0.5)


def handle(login, password, name, face, create, force):
    conn = dial()
    try:
        if not talk(conn, "HELLO", {"caller": ""}):
            return "сервер молчит на HELLO"
        if not talk(conn, "LOGIN", {"login": login, "auth": password,
                                    "errorHandler": "LoginErrorHandler",
                                    "foo": str(random.random()), "rid": "", "cache": 0}):
            return "вход не прошёл"

        chars = (talk(conn, "CHARLIST", {"errorHandler": "ErrorHandler"}) or {}).get("chars") or []
        if chars and not force:
            have = chars[0]
            return "уже есть: %s, %s %s, уровень %s" % (
                have.get("name"), have.get("race"), have.get("class"),
                (have.get("stats") or {}).get("level"))
        if not create and not force:
            return "свободен, можно создавать"
        if chars:
            talk(conn, "CHARDELETE", {"id": chars[0]["id"], "errorHandler": "CharDeleteErrorHandler"})

        made = talk(conn, "CHARCREATE", {
            "race": face["race"], "gender": face["gender"], "class": face["class"],
            "name": name,
            "misc": {"hair_color": face["hair"], "cloth_color": face["cloth"],
                     "skin_color": face["skin"], "features": [1]},
            "errorHandler": "CharCreateErrorHandler"})
        if not made or not (made.get("char") or {}).get("id"):
            # сервер отвечает по-разному: то кодом, то текстом, то молчит вовсе -
            # показываем всё, что пришло, иначе причину не угадать
            if not made:
                return "создать не вышло: ответа нет"
            said = {k: v for k, v in made.items()
                    if k not in ("type", "tag", "_uid", "_to_user", "_from_user")}
            return "создать не вышло: %s" % json.dumps(said, ensure_ascii=False)[:200]
        char_id = made["char"]["id"]

        # входим в игру: только теперь сервер считает обучение начатым
        chosen = talk(conn, "CHARSELECT", {"id": char_id, "errorHandler": "CharSelectErrorHandler"})
        if not chosen or not chosen.get("noob"):
            return "создан %s, но обучение не началось - расу не сменить" % char_id
        drain(conn, 2.0)

        talk(conn, "CUSTOMIZE", {"misc": {"hair_color": face["hair"],
                                          "cloth_color": face["cloth"],
                                          "skin_color": face["skin"]},
                                 "name": name, "race": face["race"],
                                 "class": face["class"], "gender": face["gender"]})
        talk(conn, "SEARCHPERSON", {"name_mask": name})
        drain(conn, 1.0)
        return "создан %s: %s %s, %s" % (char_id, face["race"], face["class"], name)
    finally:
        conn.close()


def check(login, password):
    conn = dial()
    try:
        talk(conn, "HELLO", {"caller": ""})
        talk(conn, "LOGIN", {"login": login, "auth": password,
                             "errorHandler": "LoginErrorHandler",
                             "foo": str(random.random()), "rid": "", "cache": 0})
        chars = (talk(conn, "CHARLIST", {"errorHandler": "ErrorHandler"}) or {}).get("chars") or []
        if not chars:
            return "пусто"
        c = chars[0]
        m = c.get("misc") or {}
        return "%-14s %-9s %-9s уровень %-2s волосы %s" % (
            c.get("name"), c.get("race"), c.get("class"),
            (c.get("stats") or {}).get("level"), m.get("hair_color"))
    finally:
        conn.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="создание персонажей для ботов")
    ap.add_argument("--create", action="store_true", help="создать недостающих")
    ap.add_argument("--force", action="store_true", help="пересоздать всех заново")
    ap.add_argument("--names", help="имена через запятую, по одному на аккаунт")
    ap.add_argument("--style", choices=("human", "clan"), default="human",
                    help="human - массовка под живых игроков, clan - наши белые деволарки")
    ap.add_argument("--pause", type=float, default=3.0,
                    help="пауза между аккаунтами, чтобы не частить входами")
    ap.add_argument("--verify", action="store_true",
                    help="в конце обойти всех заново и показать, что получилось")
    args = ap.parse_args(argv)

    pairs = accounts.load()
    if not pairs:
        raise SystemExit("список аккаунтов пуст, заполните accounts.txt")
    names = [n.strip() for n in args.names.split(",")] if args.names else []
    taken = set()

    for i, (login, password) in enumerate(pairs):
        name = names[i] if i < len(names) else looks.name_for(i, taken)
        taken.add(name)
        face = looks.look(i, args.style)
        print("%-16s %-18s %-11s %-9s -> " % (login, name, face["race"], face["class"]),
              end="", flush=True)
        try:
            print(handle(login, password, name, face, args.create, args.force))
        except Exception as exc:
            print("ошибка: %s" % exc)

    print("\nчто получилось:")
    for login, password in pairs:
        try:
            print("  %-8s %s" % (login, check(login, password)))
        except Exception as exc:
            print("  %-8s ошибка: %s" % (login, exc))


if __name__ == "__main__":
    main()
