import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from socketserver import BaseRequestHandler, TCPServer
from tempfile import TemporaryDirectory

from magic_bots.net import Connection, pack


ENTRYPOINT = Path(__file__).resolve().parents[2] / "main.py"


class ProbeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.requests = []
        self.closed = threading.Event()

    def server(self, replies):
        class Handler(BaseRequestHandler):
            def handle(handler):
                conn = Connection.__new__(Connection)
                conn.sock, conn.buf, conn.tag = handler.request, b"", 0
                try:
                    while True:
                        for kind, data in conn.poll(timeout=0.25):
                            self.requests.append((kind, data))
                            for response, body in replies.get(kind, ()):
                                if response == kind or response == "ERROR":
                                    body = {"tag": data["tag"], **body}
                                conn.sock.sendall(pack(response, body))
                except (ConnectionError, OSError):
                    self.closed.set()

        server = TCPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        return server.server_address

    def probe(self, *args):
        return subprocess.run(
            [sys.executable, str(ENTRYPOINT), "probe", *args],
            cwd=self.directory, env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, text=True, encoding="utf-8", timeout=10,
        )

    def test_default_probe_requests_only_hello(self):
        host, port = self.server({"HELLO": [("HELLO", {"version": "0.0.14"})]})
        config = self.directory / "config.json"
        config.write_text(json.dumps({"game": {"host": host, "port": port, "char": "ignored"}}),
                          encoding="utf-8")
        before = config.read_bytes()

        result = self.probe()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("HELLO", result.stdout)
        self.assertIn("0.0.14", result.stdout)
        self.assertTrue(self.closed.wait(1))
        self.assertEqual([name for name, _ in self.requests], ["HELLO"])
        self.assertEqual(config.read_bytes(), before)
        self.assertFalse((self.directory / "accounts.txt").exists())

    def test_account_probe_checks_world_state_without_game_actions(self):
        login, password, character = "fixture-login", "fixture-password", "fixture-character"
        host, port = self.server({
            "HELLO": [("HELLO", {"version": "0.0.14"})],
            "LOGIN": [("LOGIN", {})],
            "CHARLIST": [("CHARLIST", {"chars": [{"id": 6}, {"id": "person-7", "name": character}]})],
            "CHARSELECT": [
                ("CHARROUND", {}),
                ("GROUPFIGHTCONFIRMSHOW", {"battle_id": "test"}),
                ("CHARSELECT", {}),
            ],
            "GETROOM": [("GETROOM", {"room": {"map": "2:37"}})],
            "GETCHARINFO": [("GETCHARINFO", {"char": {"id": "person-7", "name": character}})],
            "CHARPOSITION": [("CHARPOSITION", {"x": 4, "y": 8})],
            "GETSPELLBOOK": [("GETSPELLBOOK", {"abilities": []})],
        })
        accounts_path = self.directory / "bots.txt"
        accounts_path.write_text(f"{login}:{password}\n", encoding="utf-8")
        config = self.directory / "diagnostic.json"
        config.write_text(json.dumps({
            "game": {"host": host, "port": port, "char": 1},
            "accounts": accounts_path.name,
        }), encoding="utf-8")
        before = config.read_bytes()

        result = self.probe("--config", str(config), "--account", login)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.closed.wait(1))
        self.assertEqual([name for name, _ in self.requests], [
            "HELLO", "LOGIN", "CHARLIST", "CHARSELECT",
            "GETROOM", "GETCHARINFO", "CHARPOSITION", "GETSPELLBOOK",
        ])
        requests = dict(self.requests)
        self.assertEqual(requests["LOGIN"]["auth"], password)
        self.assertEqual(requests["CHARSELECT"]["id"], "person-7")
        self.assertEqual(requests["GETCHARINFO"]["id"], "person-7")
        self.assertIn("GETSPELLBOOK", result.stdout)
        for private in (login, password, character):
            self.assertNotIn(private, result.stdout + result.stderr)
        self.assertEqual(config.read_bytes(), before)
        self.assertFalse((self.directory / "config.json").exists())

    def test_login_failure_reports_stage_and_closes_connection(self):
        login, password = "fixture-login", "fixture-password"
        host, port = self.server({
            "HELLO": [("HELLO", {"version": "0.0.14"})],
            "LOGIN": [("ERROR", {"error": "LoginFailed", "text": f"{login}:{password}"})],
        })
        (self.directory / "config.json").write_text(
            json.dumps({"game": {"host": host, "port": port}}), encoding="utf-8",
        )
        (self.directory / "accounts.txt").write_text(f"{login}:{password}\n", encoding="utf-8")

        result = self.probe("--account", login)

        self.assertEqual(result.returncode, 1)
        self.assertIn("LOGIN", result.stderr)
        self.assertNotIn(login, result.stdout + result.stderr)
        self.assertNotIn(password, result.stdout + result.stderr)
        self.assertTrue(self.closed.wait(1))
        self.assertEqual([kind for kind, _ in self.requests], ["HELLO", "LOGIN"])

    def test_account_outside_enabled_list_never_connects(self):
        login = "disabled-fixture"
        host, port = self.server({})
        (self.directory / "config.json").write_text(
            json.dumps({"game": {"host": host, "port": port}, "skip": [login]}), encoding="utf-8",
        )
        (self.directory / "accounts.txt").write_text(f"{login}:fixture-password\n", encoding="utf-8")

        for name in (login, "unknown-fixture"):
            with self.subTest(name=name):
                result = self.probe("--account", name)
                self.assertEqual(result.returncode, 1)
                self.assertIn("Аккаунт", result.stderr)
                self.assertNotIn(name, result.stdout + result.stderr)
        self.assertFalse(self.closed.is_set())
        self.assertEqual(self.requests, [])

    def test_invalid_port_is_reported_as_a_configuration_error(self):
        (self.directory / "config.json").write_text(
            '{"game":{"host":"127.0.0.1","port":1e400}}', encoding="utf-8",
        )

        result = self.probe()

        self.assertEqual(result.returncode, 1)
        self.assertIn("Настройки", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
