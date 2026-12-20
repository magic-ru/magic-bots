import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from magic_bots.activities.dungeon import Dungeon
from magic_bots.activities.party import Party
from magic_bots.client import Client


class DungeonInviteTest(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        clock = patch("magic_bots.activities.dungeon.time.monotonic", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        with patch("magic_bots.client.settings.server", return_value=("127.0.0.1", 1)):
            self.client = Client("leader", "fixture")
        self.client.uid = "leader"
        self.client.stats["level"] = 6
        self.client.send = Mock()
        self.client.until = lambda ready, seconds: ready()
        self.party = Party()
        self.dungeon = Dungeon({"size": 3})
        self.dungeon.settled = 1
        self.bot = SimpleNamespace(
            login="leader", room_id=1, client=self.client, shared={"party": self.party},
            say=Mock(), linger=Mock(),
        )
        world = self.dungeon.options["world"]
        self.party.wait("first", "first", world)
        self.party.wait("second", "second", world)

    def gather(self):
        self.dungeon.gather(self.bot, None, {"from": 1})

    def invite_targets(self):
        return [call.args[1]["id"] for call in self.client.send.call_args_list
                if call.args[0] == "INVITEGROUP"]

    def test_pending_invite_is_not_replaced_on_next_step(self):
        self.gather()
        self.now += 4
        self.gather()

        self.assertEqual(self.invite_targets(), ["person-first"])

    def test_no_reply_moves_to_next_candidate_after_timeout(self):
        self.gather()
        self.now += 15
        self.gather()

        self.assertEqual(self.invite_targets(), ["person-first", "person-second"])

    def test_group_confirmation_allows_the_next_invite_immediately(self):
        self.gather()
        self.client.absorb("GROUPINFO", {
            "leader": "person-leader",
            "members": [{"id": "person-leader"}, {"id": "person-first"}],
        })
        self.gather()

        self.assertEqual(self.invite_targets(), ["person-first", "person-second"])

    def test_group_members_can_be_matched_to_both_room_id_formats(self):
        self.client.absorb("GROUPINFO", {
            "leader": "person-leader",
            "members": [{"id": "person-leader"}, {"id": "person-first"}, {"id": "person-second"}],
        })
        self.client.remember_room({"objects": [
            {"id": "first", "obj_class": "person", "x": 1, "y": 2},
            {"id": "person-second", "obj_class": "person", "x": 1, "y": 3},
        ]})
        self.bot.shared["ours"] = {"lead": "leader", "one": "first", "two": "second"}

        self.assertEqual(self.dungeon.mates(self.bot), ({"first", "second"}, {"first", "second"}))
