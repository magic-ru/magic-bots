"""Панель управления в браузере.

Ничего кроме стандартной библиотеки: ThreadingHTTPServer отдаёт страницу и
несколько ответов JSON, страница опрашивает состояние раз в секунду. На сервере
поэтому достаточно git pull и python main.py - ставить нечего.

    GET  /                   страница
    GET  /login              страница входа
    GET  /api/state          кто где и чем занят, настройки, какие занятия есть
    GET  /api/log?since=N    строки лога с курсором
    GET  /api/accounts       список аккаунтов, как он лежит в файле
    POST /api/login          ключ со страницы входа
    POST /api/logout         забыть ключ
    POST /api/accounts       записать список
    POST /api/start          сохранить настройки и выпустить ботов
    POST /api/stop           остановить
    POST /api/bot            убрать или вернуть в игру одного бота
    POST /api/config         сохранить настройки, не запуская

Доступ по ключу - это web.token из config.json; нет его в настройках, они его сами
и придумают. Без ключа отдаются только страница входа и то, чем она себя рисует:
человека перебрасывает на /login, а панель получает 401 и уходит туда сама. Принятый
ключ лежит в куке месяц, скриптам страницы он не виден.

Ключ можно передать и ссылкой - http://адрес:8080/?token=слово: сервер положит его в
куку и уберёт из адреса, чтобы не остался в истории браузера.

Слушаем на всех адресах: панель чаще нужна на сервере, а закрыта она ключом. Нужна
только своей машине - web.host = 127.0.0.1, и тогда ходить через
ssh -L 8080:localhost:8080.
"""
import copy
import hmac
import json
import os
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote

from magic_bots import accounts, activities, human, settings

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".woff2": "font/woff2",
}
LOCAL = ("127.0.0.1", "localhost", "::1")
# что отдаём и без ключа: страница входа и то, чем она себя рисует
OPEN = ("/login", "/ui.css", "/icon.svg", "/robots.txt")


def open_path(path):
    return path in OPEN or path.startswith("/fonts/")
COOKIE_LIFE = 30 * 24 * 3600


def cookie_for(token):
    """Ключ в куке: скриптам страницы он не нужен, поэтому HttpOnly."""
    return ("token=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Lax"
            % (quote(token), COOKIE_LIFE))


FORGET = "token=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"


class Panel:
    """Что панель показывает и чем управляет."""

    def __init__(self, fleet, config, path=settings.CONFIG_FILE):
        self.fleet = fleet
        self.config = config
        self.path = path
        self.lock = threading.RLock()

    def state(self):
        state = self.fleet.state()
        with self.lock:
            config = self.config
            available = self.accounts()
        state["config"] = config
        # какие занятия есть и что у них настраивается - панель строит форму по этому,
        # чтобы список занятий не пришлось держать ещё и в javascript
        state["kinds"] = [{"key": key,
                           "name": activities.KINDS[key].name,
                           "defaults": activities.KINDS[key].defaults,
                           "labels": activities.KINDS[key].labels,
                           "optional": key in activities.CHOICES}
                          for key in activities.ORDER]
        state["accounts"] = len(available)
        # кого сервер не пустил: их места в составах всё равно пустуют, и панель
        # вычитает их из свободных
        state["rejected"] = sorted(self.fleet.rejected.intersection(available))
        state["guarded"] = bool((config.get("web") or {}).get("token"))
        # повадки панель рисует по этому же образцу: что бывает и как называется
        state["human"] = {"defaults": dict(human.DEFAULTS), "labels": dict(human.LABELS)}
        return state

    def accounts(self, text=None):
        skip = set(self.config.get("skip") or ())
        if text is None:
            text = accounts.read(self.accounts_path())
        return [login for login, _ in accounts.parse(text) if login not in skip]

    def accounts_path(self):
        return self.config.get("accounts") or accounts.ACCOUNTS_FILE

    def accounts_text(self):
        with self.lock:
            text = accounts.read(self.accounts_path())
            return {"text": text, "count": len(self.accounts(text))}

    def save_accounts(self, text):
        """Список правят в панели: выпущенные боты возьмут его при следующем пуске."""
        with self.lock:
            count = accounts.write(text, self.accounts_path())
        return {"ok": True, "why": "аккаунтов в списке: %d" % count}

    # ---- управление --------------------------------------------------------

    def apply(self, incoming):
        """Принять настройки после проверки и записи на диск."""
        with self.lock:
            fresh = settings.merge(copy.deepcopy(self.config), incoming)
            settings.check(fresh)
            settings.save(fresh, self.path)
            self.config = fresh
            self.fleet.config = fresh
            self.fleet.rename()      # имена составов правят на ходу, боты их держат
            return fresh

    def start(self, incoming=None):
        with self.lock:
            if incoming:
                self.apply(incoming)
            if not self.fleet.start():
                return {"ok": False, "why": "боты уже работают"}
        return {"ok": True, "why": "выпускаю ботов"}

    def bot(self, login, action):
        """Один бот: убрать из игры или вернуть обратно."""
        if not login:
            return {"ok": False, "why": "не сказано, кого"}
        if action == "stop":
            ok, why = self.fleet.halt_bot(login)
        elif action == "start":
            ok, why = self.fleet.wake_bot(login)
        else:
            return {"ok": False, "why": "не понял, что сделать: %s" % action}
        return {"ok": ok, "why": why}

    def stop(self):
        if not self.fleet.stop(background=True):
            return {"ok": False, "why": "боты уже останавливаются или остановлены"}
        return {"ok": True, "why": "останавливаю"}


def handler_for(panel, token):
    class Handler(BaseHTTPRequestHandler):
        server_version = "magic-world-bots"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass        # свой лог есть, а этот только мешает

        # ---- ответы --------------------------------------------------------

        def answer(self, code, body, kind="text/plain; charset=utf-8", cookie=None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Robots-Tag", "noindex, nofollow, noarchive")
            self.send_header("Referrer-Policy", "no-referrer")
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()
            self.wfile.write(body)

        def as_json(self, data, cookie=None, code=HTTPStatus.OK):
            self.answer(code, json.dumps(data, ensure_ascii=False),
                        "application/json; charset=utf-8", cookie)

        def go(self, where, cookie=None):
            """Переселить браузер: со страницы входа внутрь и обратно."""
            self.send_response(HTTPStatus.FOUND)
            self.send_header("Location", where)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Robots-Tag", "noindex, nofollow, noarchive")
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.end_headers()

        def as_file(self, name, cookie=None):
            safe = os.path.normpath(name.lstrip("/")).replace("\\", "/")
            if safe.startswith(".."):
                return self.answer(HTTPStatus.NOT_FOUND, "нет такого файла")
            try:
                with open(os.path.join(STATIC, safe), "rb") as src:
                    body = src.read()
            except OSError:
                return self.answer(HTTPStatus.NOT_FOUND, "нет такого файла: %s" % name)
            kind = TYPES.get(os.path.splitext(safe)[1], "application/octet-stream")
            self.answer(HTTPStatus.OK, body, kind, cookie)

        # ---- доступ --------------------------------------------------------

        def granted(self, params):
            if not token:
                return True
            if self.same((params.get("token") or [""])[0]):
                return True
            for chunk in (self.headers.get("Cookie") or "").split(";"):
                name, _, value = chunk.strip().partition("=")
                if name == "token" and self.same(unquote(value)):
                    return True
            return False

        def same(self, given):
            """Сравнение ключей за одно и то же время: по длине ответа не угадать.

            Сравниваем байтами: строку с кириллицей compare_digest не берёт, а
            в поле ввода набирают что угодно.
            """
            return bool(given) and hmac.compare_digest(str(given).encode("utf-8"),
                                                       token.encode("utf-8"))

        def refuse(self, path):
            """Не пустили: человека - на страницу входа, панель - ответом, который она поймёт."""
            if path.startswith("/api/"):
                return self.as_json({"ok": False, "why": "нужен ключ", "login": True},
                                    code=HTTPStatus.UNAUTHORIZED)
            self.go("/login")

        def enter(self, given):
            """Ключ со страницы входа. Не подошёл - отвечаем не сразу."""
            if not token:
                return self.as_json({"ok": True, "why": "панель и так открыта"})
            if self.same(given):
                panel.fleet.log.add("", "панель", "вошли с %s" % self.client_address[0])
                return self.as_json({"ok": True, "why": "заходите"}, cookie_for(token))
            time.sleep(1.0)     # перебирать ключ по одному в секунду - занятие долгое
            panel.fleet.log.add("", "панель",
                                "ключ не подошёл, стучались с %s" % self.client_address[0])
            return self.as_json({"ok": False, "why": "ключ не подошёл"},
                                code=HTTPStatus.UNAUTHORIZED)

        def parts(self):
            path, _, query = self.path.partition("?")
            return path, parse_qs(query)

        # ---- запросы -------------------------------------------------------

        def do_GET(self):
            path, params = self.parts()
            # первый заход по ссылке с ключом: кладём его в куку и убираем из адреса,
            # чтобы не остался в истории браузера и в чужих логах
            if token and self.same((params.get("token") or [""])[0]):
                return self.go("/" if path == "/login" else path, cookie_for(token))
            if open_path(path):
                return self.as_file("login.html" if path == "/login" else path)
            if not self.granted(params):
                return self.refuse(path)

            if path in ("/", "/index.html"):
                return self.as_file("index.html")
            if path in ("/api/state", "/api/accounts"):
                try:
                    data = panel.state() if path == "/api/state" else panel.accounts_text()
                except (OSError, UnicodeError):
                    return self.answer(HTTPStatus.INTERNAL_SERVER_ERROR, "не читается список аккаунтов")
                return self.as_json(data)
            if path == "/api/log":
                cursor = (params.get("since") or ["0"])[0]
                try:
                    nxt, lines = panel.fleet.log.since(cursor)
                except ValueError:
                    return self.answer(HTTPStatus.BAD_REQUEST, "курсор лога должен быть целым числом")
                return self.as_json({"next": nxt, "lines": lines})
            if path.count("/") <= 2 and os.path.splitext(path)[1] in TYPES:
                return self.as_file(path)
            self.answer(HTTPStatus.NOT_FOUND, "нет такой страницы")

        def do_POST(self):
            path, params = self.parts()
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except ValueError as exc:
                return self.answer(HTTPStatus.BAD_REQUEST, "не разобрал настройки: %s" % exc)
            if not isinstance(body, dict):
                return self.answer(HTTPStatus.BAD_REQUEST, "ожидался объект JSON")

            if path == "/api/login":
                return self.enter(body.get("token"))
            if path == "/api/logout":
                return self.as_json({"ok": True, "why": "до встречи"}, FORGET)
            if not self.granted(params):
                return self.refuse(path)

            try:
                if path == "/api/start":
                    return self.as_json(panel.start(body))
                if path == "/api/stop":
                    return self.as_json(panel.stop())
                if path == "/api/config":
                    panel.apply(body)
                    return self.as_json({"ok": True, "why": "настройки сохранены"})
                if path == "/api/accounts":
                    text = body.get("text")
                    if not isinstance(text, str):
                        return self.answer(HTTPStatus.BAD_REQUEST, "список аккаунтов должен быть текстом")
                    return self.as_json(panel.save_accounts(text))
                if path == "/api/bot":
                    return self.as_json(panel.bot(body.get("login"), body.get("action")))
            except (ValueError, RuntimeError, OSError) as exc:
                return self.as_json({"ok": False, "why": str(exc)})
            self.answer(HTTPStatus.NOT_FOUND, "нет такого запроса")

    return Handler


def serve(fleet, config, path=settings.CONFIG_FILE, autostart=False):
    web = config.get("web") or {}
    host = str(web.get("host") or settings.DEFAULTS["web"]["host"])
    port = int(web.get("port") or settings.DEFAULTS["web"]["port"])
    token = str(web.get("token") or "")
    # ключ настройки заводят сами, так что пустым он бывает только если его стёрли
    # руками или передали --token "" - и тогда панель наружу не выпускаем
    if host not in LOCAL and not token:
        raise ValueError(
            "панель слушала бы на %s без ключа - её кнопки торчали бы в интернет.\n"
            "Верните web.token в config.json или поставьте web.host = 127.0.0.1\n"
            "и ходите через: ssh -L %d:localhost:%d пользователь@сервер" % (host, port, port))

    panel = Panel(fleet, config, path)
    server = ThreadingHTTPServer((host, port), handler_for(panel, token))
    server.daemon_threads = True
    # 0.0.0.0 - это «на всех адресах», ходить по нему нельзя: показываем localhost
    where = "http://%s:%d/" % (host if host not in LOCAL + ("0.0.0.0",) else "localhost", port)
    print("панель: %s%s" % (where, "?token=" + token if token else ""), flush=True)
    if host not in LOCAL:
        print("слушаем на %s - панель видно и снаружи, пускают по ключу" % host,
              flush=True)
    if autostart:
        try:
            fleet.start()
        except (RuntimeError, ValueError) as exc:
            # панель всё равно поднимаем: настройки правят в ней же
            print("ботов не выпустил: %s" % exc, flush=True)
            fleet.log.add("", "флот", "ботов не выпустил: %s" % exc)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("останавливаю")
    finally:
        fleet.stop()
        server.server_close()
