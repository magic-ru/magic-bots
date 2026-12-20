import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from magic_bots.activities.fighting import Fighting
from magic_bots.client import Client
from magic_bots.combat.aiming import sight_clear
from magic_bots.combat.brain import Brain
from magic_bots.human import Human
from magic_bots.world import Field


TURN_CHANGES = (
    ("opponent turn", "MOBROUND", {"id": "mob-15"}),
    ("fight ended", "ENDFIGHT", {}),
    ("turn already ended", "TURNFINISH", {"result": 200}),
    ("new own turn", "CHARROUND", {}),
)


class CombatFailureTest(unittest.TestCase):
    def setUp(self):
        self.client = Client("test", "test", "127.0.0.1", 1)
        self.client.uid = "7"
        self.client.cell = (1, 1)
        self.client.my_turn = True
        self.client.fight = True
        self.client.round = 2
        self.client.stats = {"ap": 2, "mp": 2, "rage": 2}
        self.client.conn = Mock()
        self.client.until = lambda ready, seconds, **kw: ready()
        self.can_continue = True
        self.brain = Brain(self.client, log=lambda _: None, human=Human({"on": False}))
        self.brain.can_continue = lambda: self.can_continue
        self.field = Field(7, 7)
        self.enemy()

    def enemy(self, cell=(2, 1), **fields):
        self.client.absorb("OBJARRIVE", {"id": "mob-15", "obj_class": "mob",
                                        "coords": {"x": cell[0], "y": cell[1]}, **fields})

    def learn(self, **cost):
        self.brain.learn([{
            "ability_id": "hit", "cost": cost,
            "aim": {"class": "Circle", "min_distance": 1, "max_distance": 3},
        }])

    def actions(self, *kinds):
        return [call.args for call in self.client.conn.send.call_args_list if call.args[0] in kinds]

    def activity(self):
        fight = Fighting()
        fight.brain = self.brain
        fight.bot = SimpleNamespace(
            client=self.client, field=self.field, claim=None, summoned=None, login="test",
            human=self.brain.human, say=Mock(), linger=Mock(), stopping=lambda: False,
            _can_continue=lambda: self.can_continue,
        )
        return fight

    def exhaust_run(self, *args):
        self.can_continue = False
        return False

    def test_expired_budget_during_thinking_does_not_start_the_turn(self):
        fight = self.activity()
        fight.bot.linger.side_effect = self.exhaust_run
        fight.brain.take_turn = Mock()

        fight.play(fight.bot)

        self.assertTrue(self.client.my_turn)
        fight.brain.take_turn.assert_not_called()
        self.assertEqual(self.actions("TURNFINISH"), [])

    def test_normal_battle_linger_can_return_false_without_cancelling_the_turn(self):
        fight = self.activity()
        fight.bot.linger.return_value = False
        fight.brain.take_turn = Mock()

        fight.play(fight.bot)

        fight.brain.take_turn.assert_called_once_with(self.field)
        self.assertEqual(self.actions("TURNFINISH"), [("TURNFINISH", {})])

    def test_expired_budget_during_combat_does_not_close_the_turn(self):
        fight = self.activity()
        fight.brain.take_turn = Mock(side_effect=self.exhaust_run)

        fight.play(fight.bot)

        self.assertEqual(self.actions("TURNFINISH"), [])

    def test_expired_budget_during_retreat_does_not_close_the_turn(self):
        fight = self.activity()
        fight.bot.claim = 10
        fight.bot.until = self.exhaust_run

        fight.play(fight.bot)

        self.assertEqual(self.actions("CHARRETREAT", "TURNFINISH"), [("CHARRETREAT", {})])

    def test_expired_budget_during_room_refresh_stops_combat_commands(self):
        self.learn(ap=1)
        self.client.ask_room = Mock(side_effect=self.exhaust_run)

        self.brain.take_turn(self.field)

        self.assertEqual(self.actions("GETCHARINFO", "CHARPOSITION", "CHARMOVE", "CHARABILITY"), [])

    def test_stop_during_aiming_pause_cancels_the_shot(self):
        self.learn(ap=1)
        self.brain.human.pause = lambda _: 0.1
        self.client.pump = Mock(side_effect=self.exhaust_run)

        self.brain.strike((1, 1), (2, 1), self.field)

        self.assertEqual(self.actions("CHARABILITY"), [])

    def test_expired_budget_while_waiting_for_a_shot_prevents_stats_query(self):
        self.learn(ap=1)
        self.client.until = self.exhaust_run

        self.brain.strike((1, 1), (2, 1), self.field)

        self.assertEqual(len(self.actions("CHARABILITY")), 1)
        self.assertEqual(self.actions("GETCHARINFO", "CHARPOSITION"), [])

    def test_expired_budget_while_waiting_for_a_move_prevents_position_query(self):
        self.client.until = self.exhaust_run

        self.brain.confirmed_move((1, 1), (2, 1), "3", 1.0)

        self.assertEqual(len(self.actions("CHARMOVE")), 1)
        self.assertEqual(self.actions("CHARPOSITION"), [])

    def test_expired_budget_after_summon_prevents_totem_and_stats_query(self):
        self.brain.learn([
            {"ability_id": "summon", "param": {"monster": 5}},
            {"ability_id": "totem", "param": {"totem": 3}},
        ])
        self.client.until = self.exhaust_run

        self.brain.support(self.field, (1, 1), (2, 1))

        self.assertEqual([body["ability_id"] for _, body in self.actions("CHARABILITY")], ["summon"])
        self.assertEqual(self.actions("GETCHARINFO", "CHARPOSITION"), [])

    def test_expired_budget_prevents_placement_confirmation(self):
        fight = self.activity()
        self.can_continue = False

        fight.finish_placement()

        self.assertEqual(self.actions("PLACEFINISH"), [])

    def test_activity_brain_observes_runtime_budget_changes_after_start(self):
        fight = self.activity()
        fight.start(fight.bot)
        self.can_continue = False

        fight.brain.confirmed_move((1, 1), (2, 1), "3", 1.0)

        self.assertEqual(self.actions("CHARMOVE"), [])

    def test_turn_thought_does_not_send_actions_for_the_previous_round(self):
        for case, kind, packet in TURN_CHANGES:
            with self.subTest(case=case):
                self.setUp()
                fight = self.activity()
                fight.bot.linger.side_effect = lambda _: self.client.absorb(kind, packet)
                fight.brain.take_turn = Mock()

                fight.play(fight.bot)

                fight.brain.take_turn.assert_not_called()
                self.assertEqual(self.actions("TURNFINISH", "CHARRETREAT"), [])

    def test_turn_already_in_progress_has_priority_over_placement(self):
        fight = self.activity()
        fight.placing = 10
        fight.play = Mock()
        with patch("magic_bots.activities.fighting.time.time", return_value=20):
            fight.step(fight.bot)

        fight.play.assert_called_once_with(fight.bot)
        self.assertEqual(self.actions("PLACEFINISH"), [])

    def test_completed_work_does_not_finish_the_next_round(self):
        for kind, packet in (("CHARROUND", {}), ("ENDFIGHT", {})):
            with self.subTest(kind=kind):
                self.setUp()
                fight = self.activity()
                fight.brain.take_turn = Mock(side_effect=lambda _: self.client.absorb(kind, packet))

                fight.play(fight.bot)

                self.assertEqual(self.actions("TURNFINISH"), [])

    def test_active_fight_or_placement_confirmation_closes_placement_wait(self):
        for kind, packet in (
            ("STARTFIGHT", {}),
            ("GETBATTLEINFO", {"status": "fight"}),
            ("PLACEFINISH", {"result": 180}),
        ):
            with self.subTest(kind=kind):
                self.setUp()
                fight = self.activity()
                fight.placing = 10
                self.client.my_turn = False
                for event, handler in (("STARTFIGHT", fight.on_fight), ("GETBATTLEINFO", fight.on_battle)):
                    self.client.on(event, handler)
                place_ack = getattr(fight, "on_place_finish", None)
                if place_ack:
                    self.client.on("PLACEFINISH", place_ack)
                self.client.absorb(kind, packet)

                with patch("magic_bots.activities.fighting.time.time", return_value=20):
                    fight.step(fight.bot)

                self.assertEqual(self.actions("PLACEFINISH"), [])

    def test_placement_counts_group_members_instead_of_other_people(self):
        for person, expected in (("person-8", True), ("person-99", False)):
            with self.subTest(person=person):
                fight = self.activity()
                fight.placing = 10
                self.client.absorb("GROUPINFO", {"leader": "person-7",
                                                 "members": [{"id": "person-7"}, {"id": "person-8"}]})
                other = {"id": person, "obj_class": "person", "coords": {"x": 3, "y": 2}}
                self.client.absorb("GETROOM", {"objects": [other]})

                with patch("magic_bots.activities.fighting.time.time", return_value=11):
                    self.assertEqual(bool(fight.placement_done()), expected)

    def test_lost_round_during_room_refresh_stops_combat_actions(self):
        for case, kind, packet in TURN_CHANGES:
            with self.subTest(case=case):
                self.setUp()
                self.learn(ap=1)

                def send(request, _):
                    if request == "GETROOM":
                        self.client.absorb(kind, packet)

                send_mock = self.client.conn.send
                send_mock.side_effect = lambda request, data: (
                    send(request, data) if request == "GETROOM" and send_mock.call_count == 1 else None
                )
                self.brain.take_turn(self.field)

                self.assertEqual(self.actions("CHARABILITY", "CHARMOVE"), [])

    def test_lost_round_during_aiming_pause_cancels_the_shot(self):
        for case, kind, packet in TURN_CHANGES:
            with self.subTest(case=case):
                self.setUp()
                self.learn(ap=1)
                self.brain.human.pause = lambda _: 0.1
                self.client.pump = Mock(side_effect=lambda _: self.client.absorb(kind, packet))

                self.brain.strike((1, 1), (2, 1), self.field)

                self.assertEqual(self.actions("CHARABILITY"), [])

    def test_shot_rechecks_target_and_resources_after_aiming_pause(self):
        for case, kind, packet, expected in (
            ("left room", "OBJLEAVE", {"id": "mob-15"}, []),
            ("died", "OBJSTATS", {"id": "mob-15", "stats": {"hp": 0}}, []),
            ("moved", "OBJMOVE", {"obj_id": "mob-15", "finish": {"x": 3, "y": 1}},
             [{"x": 3, "y": 1}]),
            ("lost action points", "STATSSET", {"stats": {"ap": 0}}, []),
        ):
            with self.subTest(case=case):
                self.setUp()
                self.learn(ap=1)
                self.brain.human.pause = lambda _: 0.1
                self.client.pump = Mock(side_effect=lambda _: self.client.absorb(kind, packet))
                self.client.conn.send.side_effect = lambda request, _: (
                    self.client.absorb("STATSSET", {"stats": {"ap": 0}})
                    if request == "CHARABILITY" else None
                )

                self.brain.strike((1, 1), (2, 1), self.field)

                self.assertEqual([body["coords"] for _, body in self.actions("CHARABILITY")], expected)

    def test_free_ability_without_reply_is_attempted_once(self):
        self.learn()

        self.assertFalse(self.brain.strike((1, 1), (2, 1), self.field))

        self.assertEqual(len(self.actions("CHARABILITY")), 1)

    def test_non_ap_cost_must_also_be_spent(self):
        for resource in ("mp", "rage"):
            for spent in (False, True):
                with self.subTest(resource=resource, spent=spent):
                    self.setUp()
                    self.learn(**{resource: 2})
                    if spent:
                        self.client.conn.send.side_effect = lambda kind, _: (
                            self.client.absorb("STATSSET", {"stats": {resource: 0}})
                            if kind == "CHARABILITY" else None
                        )

                    self.assertEqual(self.brain.strike((1, 1), (2, 1), self.field), spent)
                    self.assertEqual(len(self.actions("CHARABILITY")), 1)

    def test_move_ack_uses_confirmed_cell_without_a_position_query(self):
        self.learn(ap=1)
        self.enemy((6, 1))

        def send(kind, body):
            if kind == "CHARMOVE":
                self.client.absorb(kind, {"result": 140, "finish": body["finish"]})

        self.client.conn.send.side_effect = send

        self.assertEqual(self.brain.approach(self.field, (1, 1), (6, 1)), (3, 1))
        self.assertEqual(self.actions("CHARPOSITION"), [])

    def test_move_without_position_confirmation_is_not_replayed(self):
        self.learn(ap=1)
        self.enemy((6, 1))

        self.assertIsNone(self.brain.approach(self.field, (1, 1), (6, 1)))

        self.assertEqual(len(self.actions("CHARMOVE")), 1)

    def test_turn_routes_around_a_wall_added_in_the_fresh_room_snapshot(self):
        self.brain.learn([{"ability_id": "hit", "cost": {"ap": 1},
                          "aim": {"class": "Cross", "min_distance": 1, "max_distance": 1}}])
        enemy = {"id": "mob-15", "obj_class": "mob", "x": 2, "y": 2}

        def send(kind, body):
            if kind == "GETROOM":
                self.client.absorb(kind, {"room": {"map": "2:71;1;2:39", "objects": [enemy]}})
            elif kind == "GETCHARINFO":
                self.client.absorb(kind, {})
            elif kind == "CHARPOSITION":
                x, y = self.client.my_cell()
                self.client.absorb(kind, {"x": x, "y": y})
            elif kind == "CHARMOVE":
                finish = body["finish"]
                if finish != {"x": 2, "y": 1}:
                    self.client.absorb(kind, {"result": 140, "finish": finish})
                    self.client.absorb("STATSSET", {"stats": {"mp": 0}})
                else:
                    self.client.absorb(kind, {"result": 141})
            elif kind == "CHARABILITY":
                self.client.absorb("STATSSET", {"stats": {"ap": 0}})

        self.client.conn.send.side_effect = send

        self.brain.take_turn(self.field)

        self.assertEqual([body["finish"] for _, body in self.actions("CHARMOVE")], [{"x": 1, "y": 2}])

    def test_support_ability_requires_each_of_its_resources(self):
        for resource in ("ap", "mp", "rage"):
            with self.subTest(resource=resource):
                self.brain.learn([{"ability_id": "support", "cost": {resource: 3},
                                  "param": {"totem": 1}}])

                self.assertIsNone(self.brain.of_kind("totem", ap=2, mp=2))

    def test_dead_body_does_not_block_the_route(self):
        self.enemy((2, 1), stats={"hp": 0})

        self.assertNotIn((2, 1), self.brain.occupied())

    def test_direct_sight_checks_intermediate_cells_on_all_slopes(self):
        for case, me, target, busy, expected in (
            ("diagonal", (1, 1), (4, 4), {(2, 2)}, False),
            ("reverse diagonal", (4, 4), (1, 1), {(2, 2)}, False),
            ("shallow half-step", (1, 1), (5, 3), {(2, 2)}, False),
            ("steep half-step", (1, 1), (3, 5), {(2, 2)}, False),
            ("negative slope", (1, 4), (5, 2), {(2, 4)}, False),
            ("horizontal", (1, 1), (4, 1), {(3, 1)}, False),
            ("vertical", (1, 4), (1, 1), {(1, 3)}, False),
            ("outside segment", (1, 1), (4, 4), {(4, 4), (5, 5)}, True),
            ("same cell", (1, 1), (1, 1), {(1, 1)}, True),
        ):
            with self.subTest(case=case):
                self.assertEqual(sight_clear(me, target, busy), expected)
