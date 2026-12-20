import unittest
from unittest.mock import Mock, call

from magic_bots.client import Client


class ProtocolStateTests(unittest.TestCase):
    def setUp(self):
        self.client = Client("test", "test", host="127.0.0.1", port=1)
        self.client.uid = "7"
        self.client.conn = Mock()

    def full_room(self):
        self.client.absorb("GETROOM", {"room": {
            "room_id": 1, "map": "2:37", "name": "Площадь",
            "objects": [
                {"id": "exit-4", "obj_class": "exit", "static": 1},
                {"id": "person-8", "obj_class": "person"},
            ],
        }})

    def test_arriving_object_is_remembered(self):
        actor = {"id": "person-9", "obj_class": "person", "coords": {"x": 2, "y": 3}}
        self.client.absorb("OBJARRIVE", actor)
        self.assertEqual(self.client.things("person"), [("person-9", actor, (2, 3))])

    def test_partial_room_replaces_dynamic_objects_and_retains_static_state(self):
        self.full_room()

        self.client.absorb("GETROOMOBJECTS", {"room": {
            "room_id": "1", "objects": [{"id": "person-9", "obj_class": "person"}],
        }})

        self.assertEqual(self.client.room["map"], "2:37")
        self.assertEqual(self.client.room["name"], "Площадь")
        self.assertEqual(set(self.client.objects), {"exit-4", "person-9"})
        self.assertEqual({row["id"] for row in self.client.room["objects"]}, {"exit-4", "person-9"})

    def test_room_refresh_waits_for_a_full_room_packet(self):
        self.client.conn.poll.side_effect = [
            [("GETROOMOBJECTS", {"room": {"room_id": 1, "objects": []}})],
            [("GETROOM", {"room": {"room_id": 1, "map": "2:37"}})],
        ]

        self.assertTrue(self.client.ask_room())

        self.assertEqual(self.client.conn.poll.call_count, 2)
        self.assertEqual(self.client.room["map"], "2:37")

    def test_partial_new_room_never_reuses_previous_room_map_or_objects(self):
        self.full_room()
        self.client.absorb("CHANGEROOM", {"room_id": 2})
        self.client.absorb("GETROOMOBJECTS", {
            "objects": [{"id": "person-9", "obj_class": "person"}],
        })

        self.assertNotIn("map", self.client.room)
        self.assertEqual(set(self.client.objects), {"person-9"})
        self.assertEqual(self.client.conn.send.call_args_list, [
            call("GETROOM", {}), call("GETBATTLEINFO", {}),
        ])

    def test_failed_group_leave_preserves_members_until_success(self):
        self.client.absorb("GROUPINFO", {
            "leader": "person-7", "members": [{"id": "person-7"}, {"id": "person-8"}],
        })

        self.client.absorb("LEAVEGROUP", {"result": 2})
        self.assertEqual(self.client.in_group(), ["7", "8"])

        self.client.absorb("LEAVEGROUP", {})
        self.assertEqual(self.client.in_group(), [])

    def test_rejected_stop_requests_authoritative_position(self):
        self.client.absorb("CHARSTOP", {"result": 150})
        self.client.conn.send.assert_not_called()
        self.client.absorb("CHARSTOP", {"result": "151"})
        self.client.conn.send.assert_called_once_with("CHARPOSITION", {})

    def test_move_rejection_requests_position_and_reaches_the_listener(self):
        handler = Mock()
        self.client.on("CHARMOVE", handler)
        refused = {"result": 141, "obj_id": "person-7"}

        self.client.absorb("CHARMOVE", refused)

        self.client.conn.send.assert_called_once_with("CHARPOSITION", {})
        handler.assert_called_once_with(refused)

    def test_confirmed_turn_finish_ends_current_turn(self):
        self.client.my_turn = True
        self.client.absorb("TURNFINISH", {"result": 201})
        self.assertTrue(self.client.my_turn)
        self.client.absorb("TURNFINISH", {"result": "200"})
        self.assertFalse(self.client.my_turn)

    def test_refused_rest_does_not_change_healing_state(self):
        self.client.absorb("CHARREST", {"result": 341})
        self.assertFalse(self.client.resting)
        self.client.absorb("CHARREST", {"result": "340", "healingrate": 2})
        self.assertTrue(self.client.resting)
        self.assertEqual(self.client.healing, 2)
