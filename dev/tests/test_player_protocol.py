import json
import re
import socket
import unittest
from pathlib import Path
from unittest.mock import Mock

from magic_bots.client import Client, ServerError, packet_log_data
from magic_bots.net import Connection, pack
from magic_bots.protocol import COMMANDS, EVENTS, command_for


AUDIT = Path(__file__).with_name("protocol")
CELL = {"x": 1, "y": 2}
FIELD_VALUES = {
    "answer": "yes", "bid": 1, "body": "fixture", "buyout": 100, "class": "warrior",
    "coords": CELL, "finish": CELL, "gender": "male", "id": "person-7",
    "item_id": "71", "path": "1", "race": "human", "rank": "level",
    "report": "fixture", "size": 3, "start": CELL, "state": "ready", "stat_points": {},
    "target": "person-7", "target_id": "person-7", "text": "fixture", "uid": 7,
}
EXAMPLES = {
    "ADDFOE": {"id": "person-7"},
    "ADDFRIEND": {"name": "fixture"},
    "CHARABILITY": {"ability_id": 7},
    "CUSTOMIZE": {"name": "fixture"},
    "LOGIN": {"login": "fixture", "auth": "fixture"},
    "POSTBOX_PROCESS": {"cmd": "open", "item_id": 1},
    "SPELLUNBIND": {"slot_id": 1},
    "WAREHOUSE_PROCESS": {"cmd": "put"},
}


def local_connection(sock):
    transport = Connection.__new__(Connection)
    transport.sock, transport.buf, transport.tag = sock, b"", 0
    return transport


class PlayerProtocolTest(unittest.TestCase):
    def test_inventory_matches_original_player_sources(self):
        outbound = json.loads((AUDIT / "client-outbound.json").read_text(encoding="utf-8"))
        inbound = json.loads((AUDIT / "client-inbound.json").read_text(encoding="utf-8"))
        server = json.loads((AUDIT / "server-routes.json").read_text(encoding="utf-8"))
        extra_commands = set(server["server_only_player_routes"]) - {"GETCLANINFO"}
        self.assertEqual(set(outbound["packets"]) | extra_commands, set(COMMANDS))
        self.assertEqual(set(inbound["events"]) | {"OBJAPPEAR", "GETTOURNEYSTATUS", "ITEMUNBIND"}, EVENTS)
        for kind, spec in COMMANDS.items():
            with self.subTest(kind=kind):
                self.assertLessEqual(set(spec.replies), EVENTS)
                self.assertLessEqual(set(spec.untagged), set(spec.replies))
                self.assertIs(command_for(kind), spec)

    def test_combined_reference_lists_every_type_in_each_direction(self):
        document = (AUDIT / "packets.md").read_text(encoding="utf-8")
        rows = re.findall(r"^\| `([A-Z0-9_]+)` \| (.+?) \| (.+?) \|", document, re.M)
        self.assertEqual(len(rows), len(set(COMMANDS) | EVENTS))
        self.assertEqual({name for name, sent, _ in rows if sent != "—"}, set(COMMANDS))
        self.assertEqual({name for name, _, received in rows if received != "—"}, EVENTS)

    def test_each_command_traverses_the_real_socket_transport(self):
        for kind, spec in COMMANDS.items():
            wire, peer = socket.socketpair()
            with self.subTest(kind=kind), wire, peer:
                client = Client("fixture", "fixture", "127.0.0.1", 1)
                client.conn = local_connection(wire)
                params = {key: FIELD_VALUES.get(key, 1) for key in spec.required}
                params.update(EXAMPLES.get(kind, {}))
                attachment = b"fixture" if spec.raw_data != "none" else None
                expected = spec.replies[0] if spec.replies else None
                if expected:
                    reply_data = {"tag": 1, "result": 250}
                    peer.sendall(pack(expected, reply_data))

                reply = client.request_player(kind, params, timeout=0.25, raw_data=attachment)

                (actual, body), *_ = local_connection(peer).poll(timeout=0.25)
                self.assertEqual(actual, kind)
                self.assertEqual(body, {**params, "type": kind, "tag": "1",
                                        **({"raw_data": attachment} if attachment is not None else {})})
                if expected:
                    self.assertEqual(reply, (expected, {**reply_data, "type": expected}))
                else:
                    self.assertIsNone(reply)

    def test_every_event_can_be_waited_for_and_delivered_to_a_handler(self):
        for kind in sorted(EVENTS):
            with self.subTest(kind=kind):
                client = Client("fixture", "fixture", "127.0.0.1", 1)
                client.conn = Mock()
                client.conn.poll.return_value = [(kind, {})]
                handler = Mock()
                client.on(kind, handler)

                self.assertEqual(client.wait_player_event(kind, timeout=0.25), {})
                handler.assert_called_once_with({})

    def test_request_ignores_old_tagged_error_and_accepts_group_alias(self):
        wire, peer = socket.socketpair()
        with wire, peer:
            client = Client("fixture", "fixture", "127.0.0.1", 1)
            client.conn = local_connection(wire)
            seen = Mock()
            client.on("ERROR", seen)
            peer.sendall(pack("ERROR", {"tag": 99, "error": "old"}) + pack("LEAVEGROUP", {}))

            self.assertEqual(client.request_player("GETGROUPINFO", timeout=0.25),
                             ("LEAVEGROUP", {"type": "LEAVEGROUP"}))
            seen.assert_called_once()

    def test_matching_protocol_error_is_returned_as_server_error(self):
        wire, peer = socket.socketpair()
        with wire, peer:
            client = Client("fixture", "fixture", "127.0.0.1", 1)
            client.conn = local_connection(wire)
            peer.sendall(pack("ERROR", {"tag": "1", "error": "Denied"}))

            with self.assertRaises(ServerError) as error:
                client.request_player("GETROOM", timeout=0.25)
            self.assertEqual(error.exception.kind, "Denied")

    def test_stats_push_does_not_replace_the_tagged_stats_reply(self):
        wire, peer = socket.socketpair()
        with wire, peer:
            client = Client("fixture", "fixture", "127.0.0.1", 1)
            client.conn = local_connection(wire)
            handler = Mock()
            client.on("STATSSET", handler)
            peer.sendall(pack("STATSSET", {"stats": {"hp": 1}})
                         + pack("STATSSET", {"tag": 1, "stat_points": 2}))

            _, reply = client.request_player("STATSGET", timeout=0.25)

            self.assertEqual(reply["stat_points"], 2)
            self.assertEqual(handler.call_count, 2)

    def test_invalid_or_non_player_commands_do_not_reach_the_wire(self):
        client = Client("fixture", "fixture", "127.0.0.1", 1)
        client.conn = Mock()
        for kind, params, raw in (
            ("GETROOM", {"_uid": "fixture"}, None),
            ("GETROOM", {"type": "HELLO"}, None),
            ("GETROOM", {"tag": "0"}, None),
            ("GETROOM", {}, b"fixture"),
            ("SOUNDSET", {}, None),
            ("AUCTION_BID", {"auction_id": 1, "bid": 0}, None),
            ("CHATMESSAGEPRIVATE", {"text": "fixture", "target": "person-7", "channel": "regular"}, None),
            ("CHATMESSAGEGROUP", {"text": "fixture", "channel": "trade"}, None),
            ("UNKNOWN", {}, None),
        ):
            with self.subTest(kind=kind, params=params), self.assertRaises(ValueError):
                client.send_player(kind, params, raw_data=raw)
        client.conn.send.assert_not_called()

    def test_debug_output_omits_binary_contents(self):
        packet = {"raw_data": b"private", "tag": 1}
        self.assertEqual(packet_log_data(packet), {"raw_data": "<7 байт>", "tag": 1})
        self.assertEqual(packet["raw_data"], b"private")
