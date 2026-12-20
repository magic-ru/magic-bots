import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

from magic_bots.activities.wandering import Wandering
from magic_bots.client import Client


class ClientFailureTests(unittest.TestCase):
    def setUp(self):
        self.client = self.make_client()

    def make_client(self):
        client = Client("test", "test", host="127.0.0.1", port=1)
        client.uid = "7"
        client.conn = Mock()
        return client

    def test_coordinate_shapes_are_interpreted_without_losing_valid_cells(self):
        for case, obj, expected in (
            ("flat_zero", {"x": 0, "y": 0}, (0, 0)),
            ("nested_numeric_strings", {"coords": {"x": "-3", "y": "2"}}, (-3, 2)),
            ("nested_x_only", {"coords": {"x": 3}}, None),
            ("invalid_nested_with_valid_flat_fallback", {"coords": {"x": 3}, "x": 1, "y": 4}, (1, 4)),
            ("flat_null_x", {"x": None, "y": 4}, None),
            ("flat_non_numeric_y", {"x": 1, "y": ""}, None),
            ("nested_boolean_x", {"coords": {"x": True, "y": 4}}, None),
        ):
            with self.subTest(case=case):
                self.assertEqual(self.client.cell_of(obj), expected)

    def test_position_counter_changes_only_for_authoritative_coordinates(self):
        for case, packet, expected_cell, expected_count in (
            ("missing_axis", {"x": 2}, (0, 0), 0),
            ("unknown_position", {}, (0, 0), 0),
            ("valid_position", {"x": 0, "y": 4}, (0, 4), 1),
        ):
            with self.subTest(case=case):
                client = self.make_client()
                client.cell = (0, 0)
                client.absorb("CHARPOSITION", packet)
                self.assertEqual((client.my_cell(), client.pos_n), (expected_cell, expected_count))

    def test_movement_updates_resolve_actor_and_retain_position_on_missing_fields(self):
        for case, event, packet, expected in (
            ("other_player_bare_id_delta", "OBJMOVE", {"obj_id": 8, "finish": {"x": 2, "y": 3}}, (2, 3)),
            ("other_player_partial_position", "OBJMOVE", {"id": "person-8", "finish": {"x": 2}}, (4, 5)),
            ("unknown_object_delta", "OBJMOVE", {"id": "person-9", "finish": {"x": 2, "y": 3}}, (4, 5)),
            ("own_move_without_y", "CHARMOVE", {"result": 140, "finish": {"x": 2}}, (4, 5)),
            ("own_move_with_unknown_result", "CHARMOVE", {"result": "?", "finish": {"x": 2, "y": 3}}, (4, 5)),
            ("own_move_from_string_coordinates", "CHARMOVE", {"finish": {"x": "2", "y": "3"}}, (2, 3)),
        ):
            with self.subTest(case=case):
                client = self.make_client()
                client.cell = (4, 5)
                client.remember_object({"id": "person-8", "x": 4, "y": 5})
                client.absorb(event, packet)
                cell = (client.my_cell() if event == "CHARMOVE"
                        else client.cell_of(client.objects["person-8"]))
                self.assertEqual(cell, expected)

    def test_room_snapshot_shapes_distinguish_omission_corruption_and_empty_room(self):
        for case, event, packet, expected, counter in (
            ("empty_ack", "GETROOM", {}, {"exit-2", "person-8"}, 0),
            ("invalid_nested_room", "GETROOM", {"room": []}, {"exit-2", "person-8"}, 0),
            ("invalid_full_object_collection", "GETROOM", {"objects": 1}, {"exit-2", "person-8"}, 0),
            ("partial_without_object_list", "GETROOMOBJECTS", {"room_id": "1"}, {"exit-2", "person-8"}, 0),
            ("partial_explicitly_empty", "GETROOMOBJECTS", {"room_id": "1", "objects": []}, {"exit-2"}, 0),
            ("full_explicitly_empty", "GETROOM", {"room_id": 2, "objects": []}, set(), 1),
            ("keyed_collection_without_inline_id", "GETROOM", {"objects": {"person-9": {"x": 2, "y": 3}}},
             {"person-9"}, 1),
        ):
            with self.subTest(case=case):
                client = self.make_client()
                client.remember_room({"room_id": 1, "map": "2:37", "objects": [
                    {"id": "exit-2", "static": 1}, {"id": "person-8"},
                ]})
                client.absorb(event, packet)
                self.assertEqual(set(client.objects), expected)
                self.assertEqual(client.room_n, counter)
                if event == "GETROOMOBJECTS" or counter == 0:
                    self.assertEqual(client.room["map"], "2:37")

    def test_object_deltas_merge_live_state_without_corrupting_it(self):
        for case, event, packet, previous, expected in (
            ("stats_initially_null", "OBJSTATS", {"id": "person-8", "stats": {"hp": 8}}, None, {"hp": 8}),
            ("bare_player_stats_id", "OBJSTATS", {"id": 8, "stats": {"hp": 8}}, {"hp": 9}, {"hp": 8}),
            ("malformed_stats_delta", "OBJSTATS", {"id": "person-8", "stats": [2]}, {"hp": 9}, {"hp": 9}),
            ("nested_damage_delta", "OBJABILITY", {"targets": [[{"id": 8, "stats": {"hp": 1}}]]},
             {"hp": 9, "max_hp": 10}, {"hp": 1, "max_hp": 10}),
            ("mobs_with_same_numeric_suffix_are_separate", "OBJSTATS",
             {"id": "mob-8", "stats": {"hp": 1}}, {"hp": 9}, {"hp": 9}),
        ):
            with self.subTest(case=case):
                client = self.make_client()
                client.remember_object({"id": "person-8", "stats": previous})
                client.absorb(event, packet)
                self.assertEqual(client.objects["person-8"]["stats"], expected)

    def test_player_leave_and_reappearance_reconcile_aliases(self):
        self.client.absorb("OBJARRIVE", {"id": "person-8", "x": 1, "y": 2})
        self.client.absorb("OBJAPPEAR", {"id": 8, "x": 4, "y": 5})
        self.assertEqual([self.client.cell_of(row) for row in self.client.objects.values()], [(4, 5)])
        self.client.absorb("OBJLEAVE", {"obj_id": 8})
        self.assertEqual(self.client.objects, {})

    def test_own_stats_reject_malformed_shapes_and_other_characters(self):
        for case, event, packet, expected, info_count, stats_count in (
            ("other_players_info", "GETCHARINFO", {"char": {"id": "person-8", "stats": {"hp": 1}}},
             {"hp": 8}, 0, 0),
            ("empty_legacy_info_ack", "GETCHARINFO", {}, {"hp": 8}, 1, 0),
            ("own_stats_missing_id_in_info", "GETCHARINFO", {"char": {"stats": {"ap": 3}}},
             {"hp": 8, "ap": 3}, 1, 0),
            ("own_info_without_good_stats", "GETCHARINFO", {"char": {"id": 7, "stats": [1]}},
             {"hp": 8}, 1, 0),
            ("stats_notification_without_stats", "STATSSET", {}, {"hp": 8}, 0, 0),
            ("stats_notification_with_bad_shape", "STATSSET", {"stats": "?"}, {"hp": 8}, 0, 0),
        ):
            with self.subTest(case=case):
                client = self.make_client()
                client.stats = {"hp": 8}
                client.absorb(event, packet)
                self.assertEqual((client.stats, client.info_n, client.stats_n),
                                 (expected, info_count, stats_count))

    def test_group_snapshot_keeps_or_replaces_members_by_payload_shape(self):
        before = {"leader": "7", "members": ["7", "8"]}
        for case, packet, expected, leader in (
            ("heartbeat_without_members", {}, ["7", "8"], True),
            ("invalid_members_collection", {"members": 1}, ["7", "8"], True),
            ("all_rows_invalid", {"members": [None, "?"], "leader": 7}, ["7", "8"], True),
            ("mixed_rows_and_duplicates", {"members": [None, {"id": "person-7"}, {"id": 7}, {"id": 9}]},
             ["7", "9"], True),
            ("cleared_by_authoritative_empty_members", {"leader": "person-7", "members": []}, [], False),
        ):
            with self.subTest(case=case):
                client = self.make_client()
                client.group = dict(before)
                client.absorb("GROUPINFO", packet)
                self.assertEqual(client.in_group(), expected)
                self.assertEqual(client.leads_group(), leader)

    def test_incomplete_invitation_keeps_pending_invite_and_sends_no_empty_battle_confirmation(self):
        self.client.absorb("JOINCONFIRMSHOW", {"id": "person-8", "name": "First"})
        self.client.absorb("JOINCONFIRMSHOW", {"name": "Unknown"})
        self.assertEqual(self.client.invited, {"uid": "8", "name": "First"})
        self.client.absorb("GROUPFIGHTCONFIRMSHOW", {})
        self.client.absorb("GROUPFIGHTCONFIRMSHOW", {"battle_id": "round-1"})
        self.client.conn.send.assert_called_once_with(
            "GROUPFIGHTCONFIRMANSWER", {"battle_id": "round-1", "answer": "yes"},
        )

    def test_bad_optional_position_does_not_drop_the_following_health_packet(self):
        self.client.conn.poll.return_value = [
            ("CHARPOSITION", {"coords": {"x": 2}}), ("STATSSET", {"stats": {"hp": 9}}),
        ]
        self.client.pump(0)
        self.assertEqual(self.client.stats, {"hp": 9})

    def test_data_error_in_a_listener_does_not_block_other_listeners_or_packets(self):
        self.client.on("GETCHARINFO", Mock(side_effect=KeyError("optional")))
        handler = Mock()
        self.client.on("GETCHARINFO", handler)
        self.client.log = Mock()
        packet = {"char": {"id": 7}}
        self.client.conn.poll.return_value = [("GETCHARINFO", packet), ("CHARPOSITION", {"x": 1, "y": 2})]

        self.client.pump(0)

        handler.assert_called_once_with(packet)
        self.assertEqual(self.client.my_cell(), (1, 2))
        self.client.log.assert_called_once()

    def test_transport_failure_from_a_listener_remains_visible_to_reconnect_logic(self):
        self.client.on("GETCHARINFO", Mock(side_effect=ConnectionError("offline")))
        self.client.conn.poll.return_value = [("GETCHARINFO", {})]
        with self.assertRaises(ConnectionError):
            self.client.pump(0)

    def test_failed_inventory_use_result_keeps_wait_marker_and_later_reply_updates_it(self):
        self.client.absorb("ITEMUSE", {"result": "-"})
        self.assertEqual(self.client.used, 0)
        self.client.absorb("ITEMUSE", {"result": "370"})
        self.assertEqual(self.client.used, 370)

    def test_resting_packet_with_unknown_rate_does_not_hide_acknowledgment(self):
        handler = Mock()
        self.client.on("CHARREST", handler)
        self.client.absorb("CHARREST", {"healingrate": "?", "result": 340})
        self.assertTrue(self.client.resting)
        self.assertEqual(self.client.healing, 1.0)
        handler.assert_called_once()

    def test_timing_and_outcome_errors_do_not_signal_nonexistent_replies(self):
        self.client.absorb("GETBATTLEINFO", {"status": "placement", "place_timeout": "near"})
        self.assertEqual(self.client.place_left, 0)
        self.client.absorb("INTERACT", {"result": None})
        self.assertEqual(self.client.interact_n, 0)
        self.client.absorb("INTERACT", {"result": "0"})
        self.assertEqual((self.client.interact, self.client.interact_n), (0, 1))

    def test_room_transition_invalidates_preceding_battle_turn_and_placement(self):
        self.client.fight = True
        self.client.my_turn = True
        self.client.round = 2
        self.client.turn_of = "mob-8"
        self.client.battle = "old-battle"
        self.client.place_left = 5
        self.client.cell = (1, 2)

        self.client.absorb("CHANGEROOM", {"room_id": 2})

        self.assertEqual((self.client.my_turn, self.client.turn_of, self.client.battle,
                          self.client.place_left, self.client.cell), (False, "", "", 0, None))
        self.assertEqual(self.client.conn.send.call_args_list, [
            call("GETROOM", {}), call("GETBATTLEINFO", {}),
        ])

    def test_old_tagged_snapshot_after_room_change_does_not_finish_room_request(self):
        stale = {"tag": 7, "room": {"room_id": 1, "mode": "battle", "objects": []}}
        current = {"tag": "8", "room": {"room_id": "2", "mode": "normal", "objects": []}}
        listener = Mock()
        self.client.on("GETROOM", listener)
        self.assertFalse(self.client.room_pending)
        self.client.absorb("CHANGEROOM", {"room_id": 2})
        self.assertTrue(self.client.room_pending)
        self.client.conn.poll.side_effect = [[("GETROOM", stale)], [("GETROOM", current)]]

        self.assertTrue(self.client.ask_room())

        self.assertIs(self.client.room, current["room"])
        self.assertEqual(self.client.room_n, 1)
        self.assertEqual(listener.call_args_list, [call(stale), call(current)])
        self.assertFalse(self.client.room_pending)
        self.assertFalse(self.client.fight)

    def test_partial_target_snapshot_leaves_room_confirmation_pending(self):
        self.client.absorb("CHANGEROOM", {"room_id": 2})
        self.client.absorb("GETROOMOBJECTS", {"room_id": 1, "objects": [{"id": "person-8"}]})
        self.assertEqual(self.client.objects, {})

        self.client.absorb("GETROOMOBJECTS", {"room_id": "2", "objects": [{"id": "person-9"}]})
        self.client.absorb("GETROOM", {"room_id": 1, "map": "2:37"})
        self.assertEqual((self.client.room_n, set(self.client.objects)), (0, {"person-9"}))
        self.assertTrue(self.client.room_pending)

        self.client.absorb("GETROOM", {"room_id": 2, "map": "2:74"})
        self.assertEqual((self.client.room_n, self.client.room["map"]), (1, "2:74"))

    def test_full_snapshot_without_room_id_keeps_id_compatibility_and_pending_target(self):
        self.client.absorb("CHANGEROOM", {"room_id": 2})
        self.client.absorb("GETROOM", {"map": "2:74"})
        old_count = self.client.room_n

        self.client.absorb("GETROOM", {"room_id": 1, "map": "2:37"})

        self.assertEqual(self.client.room["map"], "2:74")
        self.assertGreater(old_count, 0)
        self.assertEqual(self.client.room_n, old_count)
        self.assertFalse(self.client.room_pending)

    def test_confirmed_target_does_not_block_a_future_full_room(self):
        self.client.absorb("CHANGEROOM", {"room_id": 2})
        self.client.absorb("GETROOM", {"room_id": 2, "map": "2:37"})
        self.client.absorb("GETROOM", {"room_id": 3, "map": "2:74"})

        self.assertEqual((self.client.room_n, self.client.room["room_id"]), (2, 3))

    def test_transition_without_room_id_discards_previous_target(self):
        self.client.absorb("CHANGEROOM", {"room_id": 2})
        self.client.absorb("CHANGEROOM", {})
        self.client.absorb("GETROOM", {"room_id": 3, "map": "2:74"})

        self.assertEqual((self.client.room_n, self.client.room["room_id"]), (1, 3))

    def test_second_known_target_replaces_first_before_any_confirmation(self):
        self.client.absorb("CHANGEROOM", {"room_id": 2})
        self.client.absorb("CHANGEROOM", {"room_id": 3})
        self.client.absorb("GETROOM", {"room_id": 2, "map": "2:37"})
        self.assertEqual(self.client.room_n, 0)

        self.client.absorb("GETROOM", {"room_id": "3", "map": "2:74"})
        self.assertEqual((self.client.room_n, self.client.room["room_id"]), (1, "3"))

    def test_room_loading_ignores_old_position_updates_but_keeps_raw_events(self):
        for event, packet in (
            ("CHARPOSITION", {"x": 4, "y": 2}),
            ("CHARMOVE", {"result": 140, "finish": {"x": 4, "y": 2}}),
            ("GETCHARINFO", {"char": {"id": 7, "coords": {"x": 4, "y": 2}}}),
            ("CHARMOVE", {"result": 141}),
            ("CHARSTOP", {"result": 151}),
        ):
            with self.subTest(event=event, packet=packet):
                client = self.make_client()
                client.absorb("CHANGEROOM", {"room_id": 2})
                client.conn.send.reset_mock()
                listener = Mock()
                client.on(event, listener)

                client.absorb(event, packet)

                self.assertEqual((client.my_cell(), client.pos_n), (None, 0))
                client.conn.send.assert_not_called()
                listener.assert_called_once_with(packet)

    def test_full_room_discards_old_coordinate_cache_and_accepts_fresh_position(self):
        self.client.absorb("GETCHARINFO", {"char": {"id": 7, "coords": {"x": 4, "y": 2}}})
        self.client.absorb("CHANGEROOM", {"room_id": 2})
        self.client.absorb("GETCHARINFO", {"char": {"id": 7, "x": 1, "y": 2, "stats": {"hp": 8}}})
        self.client.absorb("GETROOM", {"room_id": 2, "objects": []})
        self.assertIsNone(self.client.my_cell())

        self.client.absorb("CHARPOSITION", {"x": 7, "y": 3})

        self.assertEqual((self.client.my_cell(), self.client.pos_n), ((7, 3), 1))
        self.assertEqual(self.client.stats, {"hp": 8})

    def test_reconnect_full_battle_room_keeps_wandering_disabled(self):
        self.client.absorb("GETROOM", {"room": {"room_id": 2, "mode": "battle", "objects": []}})

        self.assertTrue(self.client.fight)
        self.assertEqual(self.client.situation, "fight")
        self.assertFalse(Wandering().allowed(SimpleNamespace(client=self.client)))

    def test_reconnect_explicit_battle_info_restores_fight_without_start_fight(self):
        self.client.absorb("GETROOM", {"room": {"room_id": 2, "objects": []}})
        self.client.absorb("GETBATTLEINFO", {"room_id": "2", "status": "fight", "battle_id": "fresh"})
        self.client.absorb("MOBROUND", {"id": "mob-8"})

        self.assertTrue(self.client.fight)
        self.assertEqual((self.client.battle, self.client.turn_of), ("fresh", "mob-8"))
        self.assertFalse(Wandering().allowed(SimpleNamespace(client=self.client)))

    def test_battle_info_for_a_different_room_cannot_reopen_a_finished_fight(self):
        for case in ("target_pending", "target_confirmed"):
            with self.subTest(case=case):
                client = self.make_client()
                client.absorb("CHANGEROOM", {"room_id": 2})
                if case == "target_confirmed":
                    client.absorb("GETROOM", {"room_id": 2, "mode": "normal", "objects": []})
                listener = Mock()
                client.on("GETBATTLEINFO", listener)
                stale = {"status": "fight", "battle_id": "stale", "room_id": 1}
                client.absorb("GETBATTLEINFO", stale)

                self.assertEqual((client.fight, client.battle), (False, ""))
                listener.assert_called_once_with(stale)

    def test_placement_info_restores_fight_and_running_info_clears_placement_timer(self):
        self.client.absorb("GETBATTLEINFO", {"status": "placement", "place_timeout": "10", "battle_id": "current"})
        self.assertTrue(self.client.fight)
        self.assertEqual(self.client.place_left, 10.0)

        self.client.absorb("GETBATTLEINFO", {"status": "fight", "battle_id": "current"})
        self.assertTrue(self.client.fight)
        self.assertEqual(self.client.place_left, 0.0)

    def test_normal_room_snapshot_has_no_previous_battle_state(self):
        self.client.absorb("STARTFIGHT", {})
        self.client.absorb("CHARROUND", {})
        self.client.absorb("GETBATTLEINFO", {"status": "placement", "place_timeout": 4, "battle_id": "old"})
        self.client.absorb("GETROOM", {"room": {"room_id": 2, "mode": "normal", "objects": []}})

        self.assertEqual((self.client.fight, self.client.my_turn, self.client.battle, self.client.place_left),
                         (False, False, "", 0.0))

    def test_fight_lifecycle_packets_clear_previous_placement_timer(self):
        for event, expected_fight in (("STARTFIGHT", True), ("ENDFIGHT", False)):
            with self.subTest(event=event):
                client = self.make_client()
                client.place_left = 5
                client.absorb(event, {})

                self.assertEqual((client.fight, client.place_left), (expected_fight, 0.0))

    def test_health_display_tolerates_unavailable_enemy_stats(self):
        for case, stats, expected in (
            ("no_stats_yet", None, {"hp": None, "max_hp": None}),
            ("wrong_stats_container", [1], {"hp": None, "max_hp": None}),
            ("unknown_health", {"hp": "?", "max_hp": "10"}, {"hp": None, "max_hp": 10}),
            ("dead_enemy_not_listed", {"hp": "0", "max_hp": 10}, None),
        ):
            with self.subTest(case=case):
                client = self.make_client()
                client.remember_object({"id": "mob-8", "name": "Target", "x": 1, "y": 2,
                                        "obj_class": "mob", "stats": stats})
                self.assertEqual(client.foes(), [] if expected is None else [{"name": "Target", **expected}])

    def test_unavailable_own_health_values_are_reported_as_unknown(self):
        self.client.stats = {"hp": "?", "max_hp": "?"}
        self.assertEqual(self.client.health(), (0, 0))
