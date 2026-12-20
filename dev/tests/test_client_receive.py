import unittest
from unittest.mock import Mock, call, patch

from magic_bots import settings
from magic_bots.client import Client, ServerError


class ClientReceiveTest(unittest.TestCase):
    def setUp(self):
        with patch.object(settings, "server", return_value=("127.0.0.1", 1)):
            self.client = Client("test", "test")
        self.client.conn = Mock()

    def test_pump_receives_packets_after_a_matched_reply(self):
        selected = {"id": 1}
        group = {"leader": "person-1", "members": [{"id": "person-1"}]}
        self.client.conn.poll.side_effect = [[("CHARSELECT", selected), ("GROUPINFO", group)], []]

        self.assertEqual(self.client.wait("CHARSELECT"), selected)
        self.client.pump(0)

        self.assertEqual(self.client.in_group(), ["1"])
        self.client.conn.poll.assert_called_once()

    def test_room_refresh_keeps_packet_order_and_outer_reply(self):
        selected = {"id": 1}
        self.client.conn.poll.side_effect = [
            [("GETROOM", {"room": {"room_id": 2}}), ("CHARPOSITION", {"x": 1, "y": 1}),
             ("CHARSELECT", selected)],
            [("CHARPOSITION", {"x": 3, "y": 4}), ("GETCHARINFO", {"char": {"stats": {"hp": 10}}})],
        ]
        self.client.on("GETROOM", lambda room: self.client.refresh_self())

        self.assertEqual(self.client.wait("CHARSELECT"), selected)
        self.assertEqual(self.client.my_cell(), (3, 4))
        self.assertEqual(self.client.stats["hp"], 10)

    def test_next_wait_receives_the_buffered_error(self):
        self.client.conn.poll.return_value = [("HELLO", {}), ("ERROR", {"error": "AuthenticationFailed"})]
        self.client.wait("HELLO")
        self.client.conn.poll.return_value = []
        self.client.conn.send.return_value = {"tag": "2"}
        self.client.send("LOGIN")

        with self.assertRaises(ServerError) as caught:
            self.client.wait("LOGIN", timeout=0.01)

        self.assertEqual(caught.exception.kind, "AuthenticationFailed")
        self.assertTrue(caught.exception.hopeless)

    def test_late_tagged_error_does_not_fail_the_next_request(self):
        error = {"tag": "1", "error": "AuthenticationFailed"}
        login = {"tag": 2}
        errors = []
        self.client.on("ERROR", errors.append)
        self.client.conn.send.side_effect = [{"tag": "1"}, {"tag": "2"}]
        self.client.conn.poll.side_effect = [
            [("HELLO", {"tag": "1"}), ("ERROR", error)],
            [("LOGIN", login)],
        ]

        self.client.send("HELLO")
        self.client.wait("HELLO")
        self.client.send("LOGIN")

        self.assertEqual(self.client.wait("LOGIN"), login)
        self.assertEqual(errors, [error])

    def test_wait_skips_an_earlier_tagged_reply_of_the_same_kind(self):
        previous = {"tag": "3", "chars": [{"id": 1}]}
        current = {"tag": "4", "chars": [{"id": 2}]}
        self.client.conn.send.side_effect = [{"tag": "3"}, {"tag": "4"}]
        self.client.conn.poll.return_value = [("CHARLIST", previous), ("CHARLIST", current)]

        self.client.send("CHARLIST")
        self.client.send("CHARLIST")

        self.assertEqual(self.client.wait("CHARLIST"), current)

    def test_explicit_endpoint_does_not_read_default_settings(self):
        with patch.object(settings, "server", return_value=("127.0.0.1", 1)) as defaults:
            client = Client("test", "test", host="127.0.0.2", port=2)

        defaults.assert_not_called()
        self.assertEqual((client.host, client.port), ("127.0.0.2", 2))


class ClientCharacterIdTest(unittest.TestCase):
    def connected(self, char_id):
        client = Client("test", "test", host="127.0.0.1", port=1)
        conn = Mock()
        conn.poll.side_effect = [
            [("HELLO", {})],
            [("LOGIN", {})],
            [("CHARLIST", {"chars": [{"id": char_id}]})],
            [("CHARSELECT", {})],
        ]
        with patch("magic_bots.client.Connection", return_value=conn):
            client.connect()
        return client

    def test_prefixed_character_ids_work_for_invitation_and_group(self):
        leader = self.connected("person-34")
        guest = self.connected("person-85")
        leader.invite(guest.uid)
        leader.conn.send.assert_called_with("INVITEGROUP", {"id": "person-85"})
        leader.conn.poll.side_effect = [[(
            "GROUPINFO", {"leader": "person-34", "members": [{"id": "person-34"}, {"id": "person-85"}]},
        )]]

        leader.pump(0)

        self.assertEqual(leader.in_group(), [leader.uid, guest.uid])
        self.assertTrue(leader.leads_group())

    def test_character_requests_keep_the_original_wire_id(self):
        for selected, info_id in ((7, "person-7"), ("person-34", "34")):
            with self.subTest(selected=selected):
                client = self.connected(selected)
                client.conn.send.assert_called_with(
                    "CHARSELECT", {"id": selected, "errorHandler": "CharSelectErrorHandler"},
                )
                client.conn.poll.side_effect = [[("GETCHARINFO", {"char": {"id": info_id}})]]

                client.refresh_self()
                with patch("magic_bots.client.time.time", return_value=45):
                    client.heard = 0
                    client.listen()

                self.assertEqual(client.wire_uid, str(selected))
                self.assertEqual(client.conn.send.call_args_list[-3:], [
                    call("GETCHARINFO", {"id": str(selected)}), call("CHARPOSITION", {}),
                    call("GETCHARINFO", {"id": str(selected)}),
                ])

    def test_own_state_matches_bare_and_prefixed_ids(self):
        client = self.connected("person-501")
        client.absorb("GETROOM", {"objects": [
            {"id": "person-501", "obj_class": "person", "x": 1, "y": 2},
            {"id": "mob-501", "obj_class": "mob", "name": "Крыса", "x": 5, "y": 6},
        ]})

        client.absorb("OBJSTATS", {"id": "501", "stats": {"hp": 10}})
        client.absorb("OBJSTATS", {"id": "mob-501", "stats": {"hp": 2}})
        client.absorb("CHARMOVE", {"obj_id": "501", "finish": {"x": 2, "y": 3}})
        client.absorb("MOBROUND", {"id": "person-501"})

        self.assertEqual(client.stats.get("hp"), 10)
        self.assertEqual(client.my_cell(), (2, 3))
        self.assertEqual(client.me()["obj_class"], "person")
        self.assertEqual([oid for oid, _, _ in client.things()], ["mob-501"])
        self.assertEqual(client.turn_name(), "я")
        client.absorb("MOBROUND", {"id": "mob-501"})
        self.assertEqual(client.turn_name(), "Крыса")

    def test_opaque_bare_ids_keep_hyphens(self):
        client = self.connected("key-with-hyphens")
        client.absorb("GROUPINFO", {"leader": "key-with-hyphens",
                                    "members": [{"id": "person-key-with-hyphens"}]})

        self.assertEqual(client.in_group(), ["key-with-hyphens"])
        self.assertTrue(client.leads_group())
