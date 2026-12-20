import unittest
from types import SimpleNamespace
from unittest.mock import patch

from magic_bots import settings
from magic_bots.client import Client
from magic_bots.combat.brain import Brain
from magic_bots.human import Human
from magic_bots.world import Field


class CombatTacticsTest(unittest.TestCase):
    def turn(self, start, enemy, min_range, max_range, wall=None, move_cost=0):
        field = Field(5, 5)
        if wall:
            field.property = {(x, y): 2 for x in range(field.width) for y in range(field.height)}
            field.property[wall] = 1
        with patch.object(settings, "server", return_value=("127.0.0.1", 1)):
            client = Client("test", "test")
        client.uid = "self"
        client.my_turn = True
        client.cell = start
        client.stats = {"ap": 1, "mp": 1}
        room = {"objects": [{"id": "enemy", "obj_class": "mob", "x": enemy[0], "y": enemy[1]}]}
        actions = []

        def reply(kind, data):
            if kind == "GETROOM":
                client.absorb(kind, room)
            elif kind == "GETCHARINFO":
                client.absorb(kind, {})
            elif kind == "CHARPOSITION":
                client.absorb(kind, {"x": client.cell[0], "y": client.cell[1]})
            elif kind == "CHARMOVE":
                actions.append((kind, data["path"], data["finish"]))
                client.absorb("CHARPOSITION", data["finish"])
                client.absorb("STATSSET", {"stats": {"mp": 0}})
            elif kind == "CHARABILITY":
                actions.append((kind, data["coords"]))
                client.absorb("STATSSET", {"stats": {"ap": 0}})

        client.conn = SimpleNamespace(send=reply)
        brain = Brain(client, log=lambda message: None, human=Human({"on": False}))
        brain.learn([{"ability_id": "hit", "cost": {"ap": 1, "mp": move_cost},
                      "aim": {"class": "Cross", "min_distance": min_range,
                              "max_distance": max_range}}])
        brain.take_turn(field)
        return actions

    def test_steps_into_melee_range_from_diagonal(self):
        actions = self.turn((2, 2), (3, 3), 1, 1, wall=(3, 2))

        self.assertEqual(actions, [
            ("CHARMOVE", "5", {"x": 2, "y": 3}),
            ("CHARABILITY", {"x": 3, "y": 3}),
        ])

    def test_steps_back_into_ranged_abilitys_minimum_range(self):
        actions = self.turn((2, 2), (3, 2), 2, 3)

        self.assertEqual(actions, [
            ("CHARMOVE", "7", {"x": 1, "y": 2}),
            ("CHARABILITY", {"x": 3, "y": 2}),
        ])

    def test_keeps_position_when_a_shot_is_available(self):
        self.assertEqual(self.turn((1, 2), (3, 2), 2, 3), [("CHARABILITY", {"x": 3, "y": 2})])

    def test_does_not_spend_the_move_point_required_for_a_shot(self):
        self.assertEqual(self.turn((2, 2), (3, 2), 2, 3, move_cost=1), [])

    def test_skips_attack_that_requires_more_move_points(self):
        self.assertEqual(self.turn((1, 2), (3, 2), 2, 3, move_cost=2), [])
