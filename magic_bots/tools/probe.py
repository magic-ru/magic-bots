"""Проверка игрового сервера без запуска ботов."""

import argparse
import json
import re
import sys

from magic_bots import accounts, settings
from magic_bots.client import Client, ServerError
from magic_bots.net import Connection


class Probe(Client):
    stage = "Подключение"
    account_requests = {
        "LOGIN", "CHARLIST", "CHARSELECT", "GETROOM", "GETCHARINFO",
        "CHARPOSITION", "GETSPELLBOOK", "GETBATTLEINFO",
    }

    def send(self, kind, params=None):
        if kind in ("HELLO", "PONG") or (self.login_name and kind in self.account_requests):
            try:
                super().send(kind, params)
            except OSError:
                self.stage = kind
                raise

    def request(self, kind, params=None):
        self.stage = kind
        self.send(kind, params)
        return self.wait(kind)

    def wait(self, kind, timeout=5):
        self.stage = kind
        reply = super().wait(kind, timeout)
        if not isinstance(reply, dict):
            raise ValueError
        if kind == "HELLO":
            version = str(reply.get("version") or "")
            if len(version) <= 32 and re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version):
                print("HELLO — версия %s" % version)
            else:
                print("HELLO — ответ получен")
        else:
            print("%s — ответ получен" % kind)
        return reply


def read_config(path):
    try:
        with open(path or settings.CONFIG_FILE, encoding="utf-8") as src:
            saved = json.load(src)
    except FileNotFoundError:
        if path is not None:
            raise
        return {}
    if not isinstance(saved, dict):
        raise ValueError
    return saved


def main(argv=None):
    parser = argparse.ArgumentParser(prog="main.py probe", description="проверка игрового сервера")
    parser.add_argument("--config", help="файл настроек (по умолчанию config.json)")
    parser.add_argument("--account", metavar="ЛОГИН", help="аккаунт из списка ботов")
    options = parser.parse_args(argv)

    try:
        config = read_config(options.config)
        game = config.get("game") or {}
        defaults = settings.DEFAULTS["game"]
        host = game.get("host") or defaults["host"]
        port = int(game.get("port") or defaults["port"])
        if not isinstance(host, str) or not 1 <= port <= 65535:
            raise ValueError
        char_index = defaults["char"]
        login, password = options.account, ""
        if login is not None:
            char_index = int(game.get("char") or defaults["char"])
            path = config.get("accounts") or accounts.ACCOUNTS_FILE
            password = dict(accounts.load(path)).get(login)
            if not login or password is None or login in (config.get("skip") or ()):
                print("Аккаунт — отсутствует в активном списке ботов", file=sys.stderr)
                return 1
    except (AttributeError, OSError, OverflowError, TypeError, ValueError):
        print("Настройки — не удалось прочитать конфигурацию проверки", file=sys.stderr)
        return 1

    client = Probe(login or "", password, host, port, char_index=char_index)
    try:
        if login is None:
            client.conn = Connection(host, port)
            client.request("HELLO", {"caller": ""})
        else:
            client.connect()
            client.request("GETROOM")
            info = client.request("GETCHARINFO", {"id": client.wire_uid})
            if not info.get("char"):
                raise ValueError
            position = client.request("CHARPOSITION")
            if client.cell_of(position) is None:
                raise ValueError
            client.request("GETSPELLBOOK")
    except ServerError as error:
        reason = "на аккаунте нет персонажей" if error.kind == "NoChars" else "сервер отклонил запрос"
        print("%s — %s" % (client.stage, reason), file=sys.stderr)
        return 1
    except TimeoutError:
        print("%s — ответ не получен вовремя" % client.stage, file=sys.stderr)
        return 1
    except OSError:
        print("%s — соединение не установлено или прервано" % client.stage, file=sys.stderr)
        return 1
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        print("%s — неожиданный формат ответа" % client.stage, file=sys.stderr)
        return 1
    finally:
        client.close()
