import threading
import unittest
from unittest.mock import Mock, patch

from magic_bots import travel
from magic_bots.bot import Bot
from magic_bots.client import Client
from magic_bots.world import Field


class TransitionScenarios(unittest.TestCase):
    def setUp(self):
        self.bot = Bot("fixture", "fixture", [])
        self.bot.room_id = 1
        self.bot.field = Field.from_room({"map": "2:74"})
        self.bot.client = Client("fixture", "fixture", "127.0.0.1", 1)
        self.bot.client.uid = "7"
        self.bot.client.cell = (1, 0)
        self.bot.client.conn = Mock()
        self.bot.client.until = Mock(return_value=False)
        self.bot.rest = Mock(return_value=True)

    def transfer(self):
        self.bot.client.absorb("CHANGEROOM", {"room_id": 2})
        return True

    def types_sent(self):
        return [call.args[0] for call in self.bot.client.conn.send.call_args_list]

    def test_interaction_during_room_transfer_uses_no_old_object(self):
        self.bot.linger = Mock(side_effect=lambda _: self.transfer())

        self.assertIsNone(travel.touch(self.bot, "npc-1"))
        self.assertEqual(self.types_sent(), ["GETROOM", "GETBATTLEINFO"])

    def test_late_move_ack_does_not_restore_origin_or_send_stop(self):
        self.bot.linger = Mock(return_value=True)

        def wait(kind, _):
            if kind == "CHARMOVE":
                self.transfer()
                return {"result": 140, "finish": {"x": 3, "y": 0}, "path": "33"}
            return {"result": 150}

        self.bot.client.wait = Mock(side_effect=wait)

        self.assertFalse(travel.walk_to(self.bot, (3, 0), stop_next_to=False))
        self.assertEqual(self.types_sent(), ["CHARMOVE", "GETROOM", "GETBATTLEINFO"])
        self.assertIsNone(self.bot.client.cell)

    def test_last_known_room_is_not_a_completed_route_during_transfer(self):
        self.transfer()

        self.assertFalse(travel.go_to(self.bot, 1))

    def test_automatic_gameplay_responses_observe_bot_lifecycle(self):
        events = (("CHARROUND", {}, "CHARREADY"),
                  ("GROUPFIGHTCONFIRMSHOW", {"battle_id": "sample"}, "GROUPFIGHTCONFIRMANSWER"))
        for event, body, response in events:
            for mode in ("running", "halt", "fleet_stop", "deadline"):
                with self.subTest(event=event, mode=mode):
                    bot = Bot("fixture", "fixture", [], stop=threading.Event())
                    client = Client("fixture", "fixture", "127.0.0.1", 1)
                    client.conn = Mock()
                    client.connect = Mock(return_value={})
                    client.ask_room = Mock(return_value=True)
                    client.ask_group = Mock()
                    with patch("magic_bots.bot.Client", return_value=client):
                        bot.enter()
                    if mode == "halt":
                        bot.halt.set()
                    elif mode == "fleet_stop":
                        bot.stop.set()
                    elif mode == "deadline":
                        bot._run_deadline = 0

                    client.absorb(event, body)

                    sent = [call.args[0] for call in client.conn.send.call_args_list]
                    self.assertEqual(sent, [response] if mode == "running" else [])
