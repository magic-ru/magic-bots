import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from magic_bots.activities.dungeon import Dungeon
from magic_bots.activities.party import Party
from magic_bots.client import Client


class DungeonCoordinationTest(unittest.TestCase):
    def setUp(self):
        self.dungeon = Dungeon({"size": 3})
        self.world = self.dungeon.options["world"]
        self.room = 10
        self.dungeon.settled = self.room
        self.plan = {"from": self.room}
        self.party = Party()

    def bot(self, uid, leader, members):
        with patch("magic_bots.client.settings.server", return_value=("127.0.0.1", 1)):
            client = Client(uid, "fixture")
        client.uid = uid
        client.stats["level"] = 5
        client.absorb("GROUPINFO", {
            "leader": "person-" + leader,
            "members": [{"id": "person-" + member} for member in members],
        })
        client.send = Mock()
        client.until = lambda ready, timeout: ready()
        return SimpleNamespace(login=uid, room_id=self.room, client=client,
                               shared={"party": self.party}, linger=Mock(), say=Mock())

    def test_leader_invites_a_later_arrival_to_fill_an_open_slot(self):
        leader = self.bot("lead", "lead", ["lead", "member"])
        for login in ("member", "late", "extra"):
            self.party.wait(login, login, self.world)

        self.dungeon.gather(leader, None, self.plan)

        invitations = [call.args[1]["id"] for call in leader.client.send.call_args_list
                       if call.args[0] == "INVITEGROUP"]
        self.assertEqual(invitations, ["person-late"])

    def test_group_member_is_no_longer_a_recruit(self):
        member = self.bot("member", "lead", ["lead", "member"])
        self.party.wait("member", "member", self.world)
        self.party.wait("another", "another", self.world)

        self.dungeon.gather(member, None, self.plan)

        self.assertEqual(self.party.mates("another"), [])
        member.client.send.assert_not_called()

    def test_late_arrivals_leave_recruiting_to_the_active_leader(self):
        leader = self.bot("lead", "lead", ["lead", "member"])
        late = self.bot("late", "", [])
        extra = self.bot("extra", "", [])
        quiet = Dungeon({"size": 3, "invite": False})
        quiet.settled = self.room

        self.dungeon.gather(leader, None, self.plan)
        quiet.gather(late, None, self.plan)
        quiet.gather(extra, None, self.plan)
        self.dungeon.gather(late, None, self.plan)

        late.client.send.assert_not_called()

    def test_groups_recruit_independently_for_different_dungeons_in_one_room(self):
        worlds = ("first_cave", "second_cave")
        for world in reversed(worlds):
            recruit = self.bot(world, "", [])
            activity = Dungeon({"world": world, "size": 2, "invite": False})
            activity.settled = self.room
            activity.gather(recruit, None, self.plan)

        for world in worlds:
            with self.subTest(world=world):
                leader = self.bot(world + "_lead", "", [])
                activity = Dungeon({"world": world, "size": 2})
                activity.settled = self.room
                activity.gather(leader, None, self.plan)

                invitations = [call.args[1]["id"] for call in leader.client.send.call_args_list
                               if call.args[0] == "INVITEGROUP"]
                self.assertEqual(invitations, ["person-" + world])

    def test_solo_dungeon_enters_without_a_group(self):
        for members in ([], ["leader", "solo"]):
            with self.subTest(members=members):
                solo = self.bot("solo", "leader" if members else "", members)
                if not members:
                    solo.client.absorb("JOINCONFIRMSHOW", {"id": "person-leader"})
                activity = Dungeon({"size": 1})
                activity.settled = self.room

                with patch.object(activity, "enter") as enter:
                    activity.gather(solo, None, self.plan)

                enter.assert_called_once_with(solo, None, self.plan)
                self.assertEqual(solo.client.in_group(), [])
                if members:
                    solo.client.send.assert_called_once_with("LEAVEGROUP", {})
                else:
                    solo.client.send.assert_not_called()
