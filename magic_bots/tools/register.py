"""Регистрация аккаунтов для ботов.

Сайт принимает обычную форму: email, password и его повтор, отвечает JSON вида
{"status": "...", "message": "..."} - занятый логин так и говорит.

Почты идут по счёту: mwb1@game.com, mwb2@game.com и так далее. Заведённые
аккаунты дописываются в accounts.txt парой логин:пароль - оттуда их берут
остальные скрипты.

    python register.py --count 50 --password пароль
    python register.py --from 51 --count 10 --password пароль
    python register.py --count 5 --dry       показать, что будет, и выйти
"""
import argparse
import json
import os
import time
import urllib.parse
import urllib.request

SIGNUP_URL = "https://magic-world.life/a43167Hgdnjgff.php"
MAIL_PATTERN = "mwb%d@game.com"
ACCOUNTS_FILE = "accounts.txt"
PAUSE = 1.5      # между запросами: регистрация не гонка, торопиться некуда

AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:153.0) "
         "Gecko/20100101 Firefox/153.0")


def signup(email, password, timeout=20):
    """Отправить форму регистрации. Возвращает (успех, что сказал сервер)."""
    body = urllib.parse.urlencode({
        "email": email,
        "password": password,
        "password_confirm": password,
    }).encode("utf-8")
    request = urllib.request.Request(SIGNUP_URL, data=body, method="POST")
    request.add_header("Content-Type", "application/x-www-form-urlencoded")
    request.add_header("User-Agent", AGENT)
    request.add_header("Origin", "https://magic-world.life")
    request.add_header("Referer", "https://magic-world.life/")
    request.add_header("Accept", "*/*")

    with urllib.request.urlopen(request, timeout=timeout) as answer:
        raw = answer.read().decode("utf-8", "replace")
    try:
        data = json.loads(raw)
    except ValueError:
        return False, raw.strip()[:120]
    message = data.get("message") or raw.strip()[:120]
    return data.get("status") == "success", message


def remember(login, password, path=ACCOUNTS_FILE):
    """Дописать аккаунт в список ботов, если его там ещё нет."""
    known = set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as src:
            for line in src:
                line = line.strip()
                if line and not line.startswith("#"):
                    known.add(line.partition(":")[0].strip())
    if login in known:
        return False
    with open(path, "a", encoding="utf-8") as out:
        out.write("%s:%s\n" % (login, password))
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description="регистрация аккаунтов для ботов")
    ap.add_argument("--count", type=int, default=50, help="сколько завести")
    ap.add_argument("--from", dest="start", type=int, default=1, help="с какого номера")
    ap.add_argument("--password", help="общий пароль для заводимых аккаунтов")
    ap.add_argument("--pause", type=float, default=PAUSE, help="пауза между запросами")
    ap.add_argument("--dry", action="store_true", help="только показать список")
    args = ap.parse_args(argv)

    logins = [MAIL_PATTERN % n for n in range(args.start, args.start + args.count)]
    if args.dry:
        print("будет заведено %d аккаунтов: %s ... %s" % (len(logins), logins[0], logins[-1]))
        return
    if not args.password:
        raise SystemExit("нужен --password")

    done = busy = failed = 0
    for login in logins:
        try:
            ok, message = signup(login, args.password)
        except Exception as exc:
            print("%-18s ошибка связи: %s" % (login, exc))
            failed += 1
            time.sleep(args.pause)
            continue

        if ok:
            done += 1
            remember(login, args.password)
            print("%-18s заведён" % login)
        elif "занят" in message:
            busy += 1
            remember(login, args.password)   # аккаунт есть, бот на нём сгодится
            print("%-18s уже был" % login)
        else:
            failed += 1
            print("%-18s отказ: %s" % (login, message))
        time.sleep(args.pause)

    print("\nзаведено %d, уже было %d, не вышло %d" % (done, busy, failed))
    print("аккаунты дописаны в %s" % ACCOUNTS_FILE)


if __name__ == "__main__":
    main()
