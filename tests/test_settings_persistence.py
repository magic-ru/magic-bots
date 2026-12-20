import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from magic_bots import accounts, settings
from magic_bots.fleet import Fleet
from magic_bots.web.server import Panel


class SettingsPersistenceTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.directory / "config.json"
        self.config = copy.deepcopy(settings.DEFAULTS)
        self.fleet = Fleet(self.config)
        self.panel = Panel(self.fleet, self.config, self.path)
        settings.save(self.config, self.path)

    def test_failed_account_replace_preserves_existing_file(self):
        path = self.directory / "accounts.txt"
        path.write_text("old:password\n", encoding="utf-8")

        with patch("os.replace", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                accounts.write("new:password", path)

        self.assertEqual(path.read_text(encoding="utf-8"), "old:password\n")
        self.assertEqual(set(self.directory.iterdir()), {self.path, path})

    def test_failed_config_serialization_preserves_existing_file(self):
        before = self.path.read_bytes()
        with self.assertRaises(TypeError):
            settings.save({"minutes": 12, "unexpected": object()}, self.path)
        self.assertEqual(self.path.read_bytes(), before)

    def test_failed_panel_save_keeps_the_active_config(self):
        with patch.object(settings, "save", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                self.panel.apply({"minutes": 12})

        self.assertEqual(self.panel.config, self.config)
        self.assertEqual(self.fleet.config, self.config)

    def test_invalid_launch_settings_are_rejected_before_saving(self):
        for update in ({"minutes": -1}, {"minutes": 1.5}, {"start_pause": -1},
                       {"start_pause": "Infinity"}, {"start_pause": 1e308},
                       {"autostart": "false"},
                       {"squads": [{"count": 1, "minutes": -1}]}):
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.panel.apply(update)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), self.config)

    def test_partial_launch_settings_preserve_other_settings(self):
        launch = {"autostart": False, "minutes": 12, "start_pause": 0}
        self.panel.apply(launch)

        expected = {**self.config, **launch}
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), expected)
        self.assertEqual(self.fleet.config, expected)
