import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from magic_bots.bot import Bot


class RoomUpdatesTest(unittest.TestCase):
    def setUp(self):
        self.bot = Bot("sample", "fixture", [])
        self.bot.say = Mock()
        self.bot.client = SimpleNamespace(
            refresh_self=Mock(), my_cell=Mock(return_value=(1, 0)),
            things=Mock(return_value=[]),
        )
        self.first = {"room_id": 1, "name": "Первая", "map": "2:37"}
        self.second = {"room_id": 2, "name": "Вторая", "map": "2:74"}

    def test_new_room_wins_even_if_it_arrives_during_a_refresh(self):
        def refresh():
            if self.bot.client.refresh_self.call_count == 1:
                self.bot.on_room(self.second)

        self.bot.client.refresh_self.side_effect = refresh
        self.bot.on_room(self.first)

        self.assertEqual(self.bot.room_id, 2)
        self.assertEqual(self.bot.room_name, "Вторая")
        self.assertEqual(self.bot.field.height, 2)
        self.bot.say.assert_called_once()
        self.assertIn("Вторая", self.bot.say.call_args.args[0])

    def test_repeated_room_snapshot_does_not_request_known_coordinates(self):
        self.bot.on_room(self.first)
        self.bot.on_room(self.first)

        self.bot.client.refresh_self.assert_called_once_with()

    def test_same_room_requests_position_when_it_is_unknown(self):
        self.bot.on_room(self.first)
        self.bot.client.refresh_self.reset_mock()
        self.bot.client.my_cell.return_value = None

        self.bot.on_room(self.first)

        self.bot.client.refresh_self.assert_called_once_with()
