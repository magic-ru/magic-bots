import json
import threading
import unittest
from http import HTTPStatus
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from magic_bots.fleet import Log
from magic_bots.web.server import Panel, handler_for


class PanelRequestTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.accounts_path = Path(directory.name) / "accounts.txt"
        self.accounts_path.write_text("sample:example\n", encoding="utf-8")
        self.log = Log()
        panel = Panel(SimpleNamespace(log=self.log), {"accounts": self.accounts_path})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(panel, "test-key"))
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.connection = HTTPConnection(*server.server_address, timeout=2)
        self.addCleanup(self.connection.close)

    def request(self, method, path, body=None):
        self.connection.request(method, path, body, {"Cookie": "token=test-key"})
        with self.connection.getresponse() as response:
            return response.status, response.read()

    def test_post_rejects_non_object_json(self):
        for body in ("[1]", "null", "false"):
            with self.subTest(body=body):
                status, _ = self.request("POST", "/api/accounts", body)
                self.assertEqual(status, HTTPStatus.BAD_REQUEST)
                self.assertEqual(self.accounts_path.read_text(encoding="utf-8"), "sample:example\n")

    def test_accounts_rejects_missing_or_invalid_text(self):
        for body in ("{}", '{"text":null}', '{"text":1}'):
            with self.subTest(body=body):
                status, _ = self.request("POST", "/api/accounts", body)
                self.assertEqual(status, HTTPStatus.BAD_REQUEST)
                self.assertEqual(self.accounts_path.read_text(encoding="utf-8"), "sample:example\n")

    def test_accounts_accepts_explicit_empty_text(self):
        status, body = self.request("POST", "/api/accounts", '{"text":""}')
        self.assertEqual(status, HTTPStatus.OK)
        self.assertTrue(json.loads(body)["ok"])
        self.assertEqual(self.accounts_path.read_text(encoding="utf-8"), "")

    def test_log_rejects_non_numeric_cursor(self):
        status, _ = self.request("GET", "/api/log?since=unknown")
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)

    def test_log_returns_entries_for_numeric_cursor(self):
        self.log.add("sample", "Sample", "first")
        self.log.add("sample", "Sample", "second")
        status, body = self.request("GET", "/api/log?since=1")
        self.assertEqual(status, HTTPStatus.OK)
        result = json.loads(body)
        self.assertEqual(result["next"], 2)
        self.assertEqual([line["text"] for line in result["lines"]], ["second"])

    def test_login_accepts_object_json(self):
        status, body = self.request("POST", "/api/login", '{"token":"test-key"}')
        self.assertEqual(status, HTTPStatus.OK)
        self.assertTrue(json.loads(body)["ok"])
