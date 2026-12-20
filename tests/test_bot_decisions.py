import unittest
from unittest.mock import patch

from magic_bots import settings
from magic_bots.client import Client
from magic_bots.combat.brain import Brain
from magic_bots.human import Human


class CombatDecisionsTest(unittest.TestCase):
    def test_switches_target_after_killing_an_enemy(self):
        with patch.object(settings, "server", return_value=("127.0.0.1", 1)):
            client = Client("test", "test")
        client.my_turn = True
        client.stats = {"ap": 2}
        client.remember_room({"objects": [
            {"id": "first", "obj_class": "mob", "x": 1, "y": 0, "stats": {"hp": 1}},
            {"id": "second", "obj_class": "mob", "x": 2, "y": 0, "stats": {"hp": 1}},
        ]})
        brain = Brain(client, log=lambda message: None, human=Human({"on": False}))
        brain.learn([{"ability_id": "hit", "cost": {"ap": 1},
                      "aim": {"min_distance": 1, "max_distance": 2}}])

        shots = []

        def hit(ability_id, cell, slot_id=None):
            shots.append(cell)
            ap = client.stats["ap"]
            for oid, obj, at in client.things("mob"):
                if at == cell and obj["stats"]["hp"]:
                    client.absorb("OBJABILITY", {"id": oid, "stats": {"hp": 0}})
                    ap -= 1
                    break
            client.absorb("STATSSET", {"stats": {"ap": ap}})

        with patch.object(client, "use_ability", side_effect=hit), patch.object(client, "refresh_self"):
            self.assertTrue(brain.strike((0, 0), (1, 0)))

        self.assertEqual(shots, [(1, 0), (2, 0)])
