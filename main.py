"""Magic Bots: боты для Magic World, Magic Quest, Magic Reload и прочих серверов
этой игры - протокол у них общий, разные только адрес и порт.

    python main.py                панель в браузере и боты по config.json
    python main.py --no-web       только боты, без панели: для systemd и крона
    python main.py --stopped      панель поднять, ботов пока не выпускать
    python main.py --port 9000    панель на другом порту

Вспомогательное:

    python main.py chars --create                создать персонажей на аккаунтах
    python main.py register --count 50 --password слово
    python main.py spellbook --all               запасные книги заклинаний
    python main.py scout -u логин -p пароль --seconds 60
    python main.py probe                         проверить ответ сервера
    python main.py protocol [КОМАНДА]             справочник игрового протокола
    python main.py atlas --db ../magic_world/real_db.db   карта мира из базы игры

Сколько ботов, чем заняты и куда подключаться - в config.json. Панель его же и
пишет, поэтому после перезапуска всё поднимается таким, каким его оставили. Своих
настроек и списка аккаунтов в репозитории нет: первый запуск заводит их сам.
"""
import argparse
import importlib
import os
import sys

from magic_bots import accounts, settings
from magic_bots.fleet import Fleet

TOOLS = ("register", "chars", "spellbook", "scout", "probe", "protocol", "atlas")


def main():
    argv = sys.argv[1:]
    if argv and argv[0] in TOOLS:
        return importlib.import_module("magic_bots.tools.%s" % argv[0]).main(argv[1:])

    ap = argparse.ArgumentParser(prog="main.py", description="Magic Bots",
                                 epilog="инструменты: " + ", ".join(TOOLS))
    ap.add_argument("--config", default=settings.CONFIG_FILE, help="файл настроек")
    ap.add_argument("--no-web", action="store_true", help="без панели: только боты")
    ap.add_argument("--stopped", action="store_true", help="панель поднять, ботов не выпускать")
    ap.add_argument("--host", help="адрес панели, перебивает config.json")
    ap.add_argument("--port", type=int, help="порт панели")
    ap.add_argument("--token", help="пароль панели")
    ap.add_argument("--minutes", type=int, help="сколько работать; 0 - без предела")
    args = ap.parse_args(argv)

    fresh = not os.path.exists(args.config)
    try:
        config = settings.load(args.config)
    except (OSError, ValueError) as exc:
        raise SystemExit("не удалось загрузить настройки: %s" % exc)
    if fresh:
        print("настроек не было: завёл %s с настройками по умолчанию" % args.config)

    if args.host:
        config["web"]["host"] = args.host
    if args.port:
        config["web"]["port"] = args.port
    if args.token is not None:
        config["web"]["token"] = args.token
    if args.minutes is not None:
        config["minutes"] = args.minutes

    try:
        settings.check(config)
    except ValueError as exc:
        raise SystemExit("настройки не годятся: %s" % exc)

    accounts_path = config.get("accounts") or accounts.ACCOUNTS_FILE
    try:
        created = accounts.ensure(accounts_path)
    except OSError as exc:
        raise SystemExit("не удалось открыть список аккаунтов: %s" % exc)
    if created:
        print("список ботов пуст: впишите аккаунты в %s" % accounts_path)

    fleet = Fleet(config)
    if args.no_web:
        try:
            fleet.start()
        except RuntimeError as exc:
            raise SystemExit(str(exc))
        return fleet.wait()

    from magic_bots.web.server import serve
    try:
        serve(fleet, config, args.config,
              autostart=bool(config.get("autostart")) and not args.stopped)
    except ValueError as exc:
        raise SystemExit(str(exc))
    except OSError as exc:
        raise SystemExit("панель не поднялась: %s" % exc)


if __name__ == "__main__":
    raise SystemExit(main())
