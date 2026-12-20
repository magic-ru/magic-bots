"""Разведчик: заходит в игру и пишет всё, что присылает сервер.

Нужен, чтобы уточнить форматы пакетов - в коде клиента видны имена полей, но не
их реальное наполнение. Запись ложится в logs/<время>.jsonl построчно, по пакету
на строку, чтобы потом можно было грепать.

    python scout.py --seconds 120 --request GETROOM --request GETSPELLBOOK
"""
import argparse
import json
import os
import time

from magic_bots.client import Client, dump, packet_log_data


def main(argv=None):
    ap = argparse.ArgumentParser(description="запись пакетов сервера")
    ap.add_argument("-u", "--login", default=os.environ.get("MAGIC_LOGIN"))
    ap.add_argument("-p", "--password", default=os.environ.get("MAGIC_PASSWORD"))
    ap.add_argument("--host", help="адрес сервера; по умолчанию из config.json")
    ap.add_argument("--port", type=int, help="порт сервера; по умолчанию из config.json")
    ap.add_argument("--char", type=int, default=0, help="номер персонажа в списке")
    ap.add_argument("--seconds", type=int, default=60, help="сколько слушать")
    ap.add_argument("--request", action="append", default=[],
                    help="запрос после входа, можно повторять: GETROOM")
    ap.add_argument("--quiet", action="store_true", help="не печатать пакеты в консоль")
    args = ap.parse_args(argv)

    if not args.login or not args.password:
        raise SystemExit("нужны --login и --password (или MAGIC_LOGIN / MAGIC_PASSWORD)")

    os.makedirs("logs", exist_ok=True)
    path = os.path.join("logs", time.strftime("%Y%m%d-%H%M%S") + ".jsonl")
    out = open(path, "w", encoding="utf-8")
    seen = {}

    def note(kind):
        def handler(data):
            seen[kind] = seen.get(kind, 0) + 1
            out.write(json.dumps([kind, packet_log_data(data)], ensure_ascii=False) + "\n")
            if not args.quiet:
                print("<-", kind, dump(data, 300))
        return handler

    client = Client(args.login, args.password, args.host, args.port,
                    char_index=args.char, log=lambda m: print("..", m))

    # ловим всё: подписываемся лениво, поэтому оборачиваем разбор
    original = client.absorb

    def absorb(kind, data):
        note(kind)(data)
        original(kind, data)

    client.absorb = absorb

    try:
        client.connect()
        for req in args.request:
            print(">>", req)
            client.send(req, {})
        deadline = time.time() + args.seconds
        while time.time() < deadline:
            client.pump(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        client.close()
        out.close()

    print("\nзаписано в %s" % path)
    for kind, count in sorted(seen.items(), key=lambda kv: -kv[1]):
        print("  %-22s %d" % (kind, count))


if __name__ == "__main__":
    main()
