import copy
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http import HTTPStatus
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from magic_bots import accounts, settings
from magic_bots.fleet import Fleet
from magic_bots.web.server import Panel, handler_for


class SettingsFailureTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.config_path = self.directory / "config.json"
        self.accounts_path = self.directory / "accounts.txt"

    def panel(self):
        config = copy.deepcopy(settings.DEFAULTS)
        config["accounts"] = str(self.accounts_path)
        settings.save(config, self.config_path)
        return Panel(Fleet(config), config, self.config_path)

    def test_bad_file_is_rejected_without_rewriting(self):
        for case, raw in (
            ("empty array", "[]"),
            ("nonempty array", "[1]"),
            ("null", "null"),
            ("number", "12"),
            ("truncated object", '{"game":'),
            ("web is an array", '{"web":[]}'),
            ("game is a number", '{"game":7}'),
            ("account path is a list", '{"accounts":["test"]}'),
            ("skip contains a list", '{"skip":[["test"]]}'),
        ):
            with self.subTest(case=case):
                self.config_path.write_text(raw, encoding="utf-8")
                with self.assertRaises(ValueError):
                    settings.load(self.config_path)
                self.assertEqual(self.config_path.read_text(encoding="utf-8"), raw)

    def test_invalid_panel_update_preserves_disk_and_live_settings(self):
        for case, update in (
            ("web port is a name", {"web": {"port": "wrong"}}),
            ("web token is an object", {"web": {"token": {"value": "test"}}}),
            ("game port too large", {"game": {"port": 65536}}),
            ("character index is a name", {"game": {"char": "wrong"}}),
            ("squads are an object", {"squads": {"count": 1}}),
            ("squad is null", {"squads": [None]}),
            ("fractional bot count", {"squads": [{"count": 1.5}]}),
            ("bot count is boolean", {"squads": [{"count": True}]}),
            ("activity name is a list", {"squads": [{"count": 1, "do": [["arena"]]}]}),
            ("activity options are an array", {"squads": [{"count": 1, "do": {"arena": [1]}}]}),
            ("arena retry is not numeric", {"squads": [{"count": 1, "do": {"arena": {"retry": "never"}}}]}),
            ("dungeon level bounds are reversed", {"squads": [{"count": 1, "do": {"dungeon": {"levels": [8, 4]}}}]}),
            ("wander interval lacks an endpoint", {"squads": [{"count": 1, "do": {"wander": {"pause": [5]}}}]}),
            ("wander uses string endpoints", {"squads": [{"count": 1, "do": {"wander": {"pause": ["1", "2"]}}}]}),
            ("enter interval contains infinity", {"humanize": {"enter": [0, "Infinity"]}}),
            ("chat flag is a string", {"humanize": {"chat": "false"}}),
            ("unknown nested field contains NaN", {"extra": {"number": float("nan")}}),
        ):
            with self.subTest(case=case):
                panel = self.panel()
                before = self.config_path.read_bytes()
                active = panel.config
                with self.assertRaises(ValueError):
                    panel.apply(update)
                self.assertIs(panel.config, active)
                self.assertEqual(panel.fleet.config, active)
                self.assertEqual(self.config_path.read_bytes(), before)

    def test_legacy_config_forms_round_trip(self):
        for case, update in (
            ("activities declared as a list", {"squads": [{"count": "2", "do": ["arena", "wander"]}]}),
            ("scalar and reversed pause", {"humanize": {"enter": 50, "turn": [1600, 400]}}),
            ("optional launch fields", {"skip": None, "start_pause": "", "minutes": None}),
            ("nullable activity options", {"squads": [{"count": 1, "do": {"arena": None}}]}),
            ("unbounded dungeon level", {"squads": [{"count": 1, "do": {"dungeon": {"levels": [4, 0]}}}]}),
            ("numeric strings in runtime options", {"squads": [{"count": 1, "do": {"arena": {"retry": "2.5"}}}]}),
        ):
            with self.subTest(case=case):
                panel = self.panel()
                saved = panel.apply(update)
                self.assertEqual(json.loads(self.config_path.read_text(encoding="utf-8")), saved)
                self.assertEqual(panel.fleet.config, saved)

    def test_concurrent_updates_keep_both_fields(self):
        panel = self.panel()
        start = threading.Barrier(2, timeout=2)

        def apply(update):
            start.wait()
            return panel.apply(update)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(apply, {"humanize": {"chat": False}})
            second = pool.submit(apply, {"humanize": {"enter": 15}})
            first.result(timeout=3)
            second.result(timeout=3)
        result = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(result["humanize"]["enter"], 15)
        self.assertFalse(result["humanize"]["chat"])
        self.assertEqual(panel.config, result)

    def test_account_creation_preserves_an_already_created_file(self):
        self.accounts_path.write_text("test:fixture\n", encoding="utf-8")
        with patch("os.path.exists", return_value=False):
            self.assertFalse(accounts.ensure(self.accounts_path))
        self.assertEqual(self.accounts_path.read_text(encoding="utf-8"), "test:fixture\n")

    def test_invalid_login_lines_do_not_interrupt_other_accounts(self):
        for case, line in (
            ("empty login", ":bad"),
            ("login with a space", "bad login:bad"),
            ("login with a tab", "bad\tlogin:bad"),
        ):
            with self.subTest(case=case):
                self.accounts_path.write_text(line + "\ngood : fixture # заметка\n", encoding="utf-8")
                self.assertEqual(accounts.load(self.accounts_path), [("good", "fixture")])

    def test_account_count_matches_the_returned_file_revision(self):
        panel = self.panel()
        self.accounts_path.write_text("first\nsecond\n", encoding="utf-8")
        original_read = accounts.read

        def edit_after_read(path):
            text = original_read(path)
            self.accounts_path.write_text("first\n", encoding="utf-8")
            return text

        with patch.object(accounts, "read", side_effect=edit_after_read):
            result = panel.accounts_text()
        self.assertEqual(result, {"text": "first\nsecond\n", "count": 2})

    def test_panel_recovers_after_temporary_account_read_failure(self):
        panel = self.panel()
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(panel, "fixture"))
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

        def get_status(path):
            with closing(HTTPConnection(*server.server_address, timeout=2)) as connection:
                connection.request("GET", path, headers={"Cookie": "token=fixture"})
                response = connection.getresponse()
                response.read()
                return response.status

        for route, corruption in (
            ("/api/state", b"\xff"),
            ("/api/accounts", b"\xff"),
        ):
            with self.subTest(route=route):
                self.accounts_path.write_bytes(corruption)
                self.assertEqual(get_status(route), HTTPStatus.INTERNAL_SERVER_ERROR)
                self.accounts_path.write_text("test:fixture\n", encoding="utf-8")
                self.assertEqual(get_status(route), HTTPStatus.OK)
