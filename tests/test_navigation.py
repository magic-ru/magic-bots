import unittest
from unittest.mock import patch

from magic_bots.world import Field, unpack_map


class RoomMapTests(unittest.TestCase):
    def test_reuses_decoding_when_room_terrain_is_identical(self):
        room = {"room_id": 1, "map": "0:37;2:74;1:37"}
        another_room = {"room_id": 2, "map": room["map"]}
        with patch("magic_bots.world.unpack_map", wraps=unpack_map) as unpack:
            first = Field.from_room(room)
            second = Field.from_room(another_room)
        self.assertLessEqual(unpack.call_count, 1)
        self.assertEqual((first.width, first.height), (37, 4))
        self.assertEqual(second.property, first.property)

    def test_each_bot_has_its_own_field(self):
        room = {"room_id": 1, "map": "2:111"}
        first = Field.from_room(room)
        second = Field.from_room(room)
        first.blocked.add((1, 0))
        first.property[(0, 1)] = 0

        self.assertEqual(first.route((0, 0), (2, 0)), (None, (0, 0)))
        self.assertEqual(second.route((0, 0), (2, 0)), ("33", (2, 0)))
        self.assertEqual(second.walk((0, 0), (2, 1)), ("43", (2, 1)))

    def test_room_with_changed_terrain_uses_new_cells(self):
        room = {"room_id": 1, "map": "2:3"}
        first = Field.from_room(room)
        second = Field.from_room({**room, "map": "2;0;2"})

        self.assertTrue(first.free((1, 0)))
        self.assertFalse(second.free((1, 0)))
