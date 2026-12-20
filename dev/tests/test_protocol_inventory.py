import unittest

from magic_bots.client import Client


class ProtocolInventoryTests(unittest.TestCase):
    def setUp(self):
        self.client = Client("test", "test", host="127.0.0.1", port=1)
        self.food = {"item_id": "5", "name": "Провизия", "count": 2}
        self.tool = {"item_id": "7", "name": "Кирка", "count": 1}

    def test_consumable_and_full_inventory_snapshots_are_independent(self):
        self.client.absorb("INVENTORY_USABLE", {"result": 250, "items": [self.food]})
        self.client.absorb("INVENTORY", {
            "result": "250", "items": [self.food, self.tool], "money": 4, "honour": 10, "real": 0,
        })

        self.assertEqual(self.client.items, [self.food])
        self.assertEqual(self.client.find_item("Провизия"), "5")
        self.assertEqual(self.client.inventory, {"5": self.food, "7": self.tool})
        self.assertEqual(self.client.inventory_balances, {"money": 4, "honour": 10, "real": 0})

        self.client.absorb("INVENTORY_USABLE", {"items": {}})
        self.assertEqual(self.client.items, [])
        self.assertEqual(self.client.inventory, {"5": self.food, "7": self.tool})

    def test_item_delta_replaces_by_id_and_preserves_other_items(self):
        self.client.absorb("INVENTORY", {"items": {"5": self.food, "7": self.tool}, "money": 3})
        updated_food = {"item_id": 5, "name": "Провизия", "count": 3}
        quest_item = {"item_id": "questitem-8-0", "name": "Ключ"}
        self.client.absorb("INVENTORY_ITEM_ADD", {
            "result": 250, "items": [updated_food, quest_item], "honour": 6,
        })
        self.client.absorb("INVENTORY_ITEM_ADD", {"result": 250, "items": [], "money": 0})

        self.assertEqual(self.client.inventory, {"5": updated_food, "7": self.tool,
                                                 "questitem-8-0": quest_item})
        self.assertEqual(self.client.inventory_balances, {"money": 0, "honour": 6})
        self.assertEqual(self.client.items, [])

    def test_failed_or_malformed_snapshot_does_not_clear_known_state(self):
        self.client.absorb("INVENTORY", {"items": [self.tool], "money": 2})
        self.client.absorb("INVENTORY_USABLE", {"items": [self.food]})
        self.client.absorb("INVENTORY", {"result": 251, "items": [], "money": 0})
        self.client.absorb("INVENTORY_USABLE", {"result": 251, "items": []})
        self.client.absorb("INVENTORY_ITEM_ADD", {"result": 250, "items": 99})

        self.assertEqual(self.client.inventory, {"7": self.tool})
        self.assertEqual(self.client.items, [self.food])
        self.assertEqual(self.client.inventory_balances, {"money": 2})

        self.client.absorb("INVENTORY", {"result": 250, "items": []})
        self.assertEqual(self.client.inventory, {})
        self.assertEqual(self.client.items, [self.food])
