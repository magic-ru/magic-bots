import tempfile
import unittest
from pathlib import Path

from magic_bots import accounts
from magic_bots.fleet import Fleet
from magic_bots.web.server import Panel


class AccountsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "accounts.txt"

    def test_fleet_assigns_each_login_once_in_file_order(self):
        self.path.write_text(
            "alice:first\nalice:second # повтор\n# bob:disabled\nbob\n",
            encoding="utf-8",
        )
        fleet = Fleet({
            "accounts": self.path,
            "squads": [{"count": 1, "name": "первый"}, {"count": 2, "name": "второй"}],
        })

        self.assertEqual([(bot.login, bot.squad) for bot, _ in fleet.build()],
                         [("alice", "первый"), ("bob", "второй")])
        self.assertEqual(accounts.password_for("alice", self.path), "first")

    def test_save_reports_unique_logins_and_keeps_file_text(self):
        text = "alice:first\nalice:second # повтор\n# bob:disabled\nbob\n"

        self.assertEqual(accounts.write(text, self.path), 2)
        self.assertEqual(accounts.read(self.path), text)
        self.assertEqual(accounts.logins(self.path), ["alice", "bob"])

    def test_state_only_marks_rejected_accounts_still_available(self):
        self.path.write_text("good\nskipped\nrejected\n", encoding="utf-8")
        config = {"accounts": self.path, "skip": ["skipped"]}
        fleet = Fleet(config)
        fleet.rejected.update(("missing", "skipped", "rejected"))

        state = Panel(fleet, config).state()

        self.assertEqual(state["accounts"], 2)
        self.assertEqual(state["rejected"], ["rejected"])
