import heapq
import unittest
from unittest.mock import Mock, call, patch

from magic_bots import travel
from magic_bots.bot import Bot
from magic_bots.client import Client
from magic_bots.world import Field, unpack_map


ORTHOGONAL = ((0, -1), (1, 0), (0, 1), (-1, 0))
DIAGONALS = ((-1, -1), (1, -1), (1, 1), (-1, 1))
PLAYER_STEPS = ((-1, -1), (0, -1), (1, -1), (1, 0),
                (1, 1), (0, 1), (-1, 1), (-1, 0))


def oracle(start, target, cells, straight, adjacent):
    """Минимум шагов до любой подходящей клетки по независимой очереди с приоритетом."""
    steps = ORTHOGONAL if straight else ORTHOGONAL + DIAGONALS
    goals = {target}
    if adjacent:
        goals = {(target[0] + dx, target[1] + dy) for dx, dy in steps}
    todo = [(0, start)]
    seen = set()
    while todo:
        cost, here = heapq.heappop(todo)
        if here in seen:
            continue
        if here in goals:
            return cost
        seen.add(here)
        for dx, dy in steps:
            nxt = here[0] + dx, here[1] + dy
            if nxt in cells and nxt not in seen:
                heapq.heappush(todo, (cost + 1, nxt))
    return None


class RoutingFailures(unittest.TestCase):
    def test_route_matrix_agrees_with_oracle(self):
        boards = (
            ("open rectangle", 7, 4, (0, 0), (6, 3), (), (), False, None),
            ("opposite starting edge", 6, 6, (5, 0), (0, 5), (), (), False, None),
            ("corridor with detour", 5, 5, (0, 2), (4, 2),
             ((2, 0), (2, 1), (2, 2), (2, 3)), (), False, None),
            ("sealed gap", 5, 5, (0, 2), (4, 2),
             ((2, 0), (2, 1), (2, 3), (2, 4)), ((2, 2),), False, None),
            ("occupied destination", 5, 5, (1, 1), (3, 3), (), ((3, 3),), False, None),
            ("standing on occupied starting cell", 4, 6, (0, 1), (3, 5), (), ((0, 1),), False, None),
            ("approach occupied destination", 6, 6, (1, 1), (3, 3), (), ((3, 3),), True, None),
            ("diagonal neighbor of target", 6, 6, (2, 2), (3, 3), (), ((3, 3),), True, None),
            ("only diagonal exit from starting pocket", 5, 5, (0, 0), (4, 4),
             ((0, 1), (1, 0)), (), False, None),
            ("diagonal is the only landing near target", 5, 5, (0, 0), (4, 4),
             ((3, 4), (4, 3)), ((4, 4),), True, None),
            ("out of movement points midway", 7, 4, (0, 0), (6, 3), ((1, 1),), (), False, 2),
            ("movement needed around corner before approach", 5, 5, (3, 3), (2, 2),
             ((3, 2), (2, 3)), ((2, 2),), True, 2),
        )
        for name, width, height, start, target, walls, actors, adjacent, limit in boards:
            for straight in (True, False):
                with self.subTest(case=name, straight=straight):
                    field = Field(width, height)
                    cells = {(x, y) for x in range(width) for y in range(height)} - set(walls)
                    field.property = dict.fromkeys(cells, 2)
                    field.blocked = set(actors)
                    free = cells - field.blocked
                    expected = oracle(start, target, free, straight, adjacent)
                    path, finish = field.path(start, target, limit, adjacent, straight)
                    if expected is None:
                        self.assertEqual((path, finish), (None, start))
                        continue
                    self.assertEqual(len(path), expected if limit is None else min(expected, limit))
                    here = start
                    for code in path:
                        step = PLAYER_STEPS[int(code)]
                        if straight:
                            self.assertIn(step, ORTHOGONAL)
                        here = here[0] + step[0], here[1] + step[1]
                        self.assertIn(here, free)
                    self.assertEqual(here, finish)
                    if limit is None or expected <= limit:
                        dx, dy = abs(finish[0] - target[0]), abs(finish[1] - target[1])
                        self.assertEqual(dx + dy if straight else max(dx, dy), int(adjacent))

    def test_world_ties_preserve_diagonal_first(self):
        for target, path in (((4, 3), "43"), ((3, 4), "45"), ((0, 1), "07"), ((1, 0), "01")):
            with self.subTest(target=target):
                self.assertEqual(Field(6, 6).walk((2, 2), target), (path, target))

    def test_incomplete_room_layout_stays_bounded(self):
        for axis, target in (("x", (-1, 1)), ("y", (1, 37)), ("large x", (40, 0))):
            with self.subTest(axis=axis):
                self.assertEqual(Field().walk((1, 1), target), (None, (1, 1)))

    def test_blocked_unknown_map_rejects_goal_without_searching_outside_room(self):
        field = Field()
        field.blocked = {(5, 5)}
        real_free = field.free

        def watch(cell):
            if min(cell) < -12 or max(cell) > 48:
                self.fail("поиск вышел далеко за границы комнаты")
            return real_free(cell)

        field.free = watch
        self.assertEqual(field.walk((1, 1), (5, 5)), (None, (1, 1)))

    def test_map_decoder_retains_only_coordinates_before_a_broken_run(self):
        for broken in ("broken:3", "2:broken", "2:-1", "2:0", "2:2:1"):
            with self.subTest(broken=broken):
                self.assertEqual(unpack_map(f"2:2;{broken};2:5"), {(0, 0): 2, (1, 0): 2})

    def test_non_text_map_does_not_break_room_load(self):
        for malformed in (["2"], {"row": "2"}, 37):
            with self.subTest(value=malformed):
                self.assertEqual(Field.from_room({"map": malformed}).property, {})

    def test_rows_change_direction_at_the_protocol_column_count(self):
        self.assertEqual(unpack_map("0:37;2;3;"), {
            **{(x, 0): 0 for x in range(37)}, (36, 1): 2, (35, 1): 3,
        })

    def test_negative_movement_budget_never_leaves_start(self):
        self.assertEqual(Field(5, 5).route((1, 1), (3, 1), limit=-1), ("", (1, 1)))


class TravelFailures(unittest.TestCase):
    def setUp(self):
        self.bot = Bot("fixture", "", ())
        self.bot.room_id = 7
        self.bot.field = Field(8, 8)
        self.bot.rest = Mock(return_value=True)
        self.bot.linger = Mock(return_value=True)
        self.bot.say = Mock()
        self.client = Client("fixture", "", "127.0.0.1", 1)
        self.client.cell = (1, 1)
        self.client.uid = "7"
        self.client.conn = Mock()
        self.bot.client = self.client

    def packets(self, *packets):
        self.client.conn.poll.side_effect = [[packet] for packet in packets]

    def sent(self):
        return [packet.args[0] for packet in self.client.conn.send.call_args_list]

    def test_move_rejection_does_not_send_stop_or_report_arrival(self):
        self.packets(("CHARMOVE", {"result": 141}))
        self.assertFalse(travel.walk_to(self.bot, (4, 1), stop_next_to=False))
        self.assertEqual(self.sent(), ["CHARMOVE", "CHARPOSITION"])
        self.assertEqual(self.client.my_cell(), (1, 1))
        self.bot.rest.assert_not_called()

    def test_move_ack_timeout_does_not_guess_arrival(self):
        with patch.object(self.client, "wait", side_effect=TimeoutError):
            self.assertFalse(travel.walk_to(self.bot, (4, 1), stop_next_to=False))
        self.assertEqual(self.sent(), ["CHARMOVE"])
        self.assertEqual(self.client.my_cell(), (1, 1))

    def test_move_cut_short_uses_server_cell_for_stop(self):
        self.packets(("CHARMOVE", {"result": 140, "path": "3", "finish": {"x": 2, "y": 1}}),
                     ("CHARSTOP", {"result": 150}))
        self.assertFalse(travel.walk_to(self.bot, (4, 1), stop_next_to=False))
        self.client.conn.send.assert_has_calls([
            call("CHARMOVE", {"start": {"x": 1, "y": 1}, "finish": {"x": 4, "y": 1}, "path": "333"}),
            call("CHARSTOP", {"finish": {"x": 2, "y": 1}}),
        ])
        self.assertEqual(self.client.my_cell(), (2, 1))
        self.bot.rest.assert_called_once_with(2.05)

    def test_room_change_during_walk_cannot_send_stop_for_old_room(self):
        self.packets(("CHARMOVE", {"result": 140, "path": "333", "finish": {"x": 4, "y": 1}}))

        def cross_room(_):
            self.bot.room_id = 8
            self.client.cell = (6, 6)
            return True

        self.bot.rest.side_effect = cross_room
        self.assertFalse(travel.walk_to(self.bot, (4, 1), stop_next_to=False))
        self.assertEqual(self.sent(), ["CHARMOVE"])
        self.assertEqual(self.client.my_cell(), (6, 6))

    def test_stop_rejection_is_not_arrival(self):
        self.packets(("CHARMOVE", {"result": 140, "path": "333", "finish": {"x": 4, "y": 1}}),
                     ("CHARSTOP", {"result": 151}))
        self.assertFalse(travel.walk_to(self.bot, (4, 1), stop_next_to=False))
        self.assertEqual(self.sent(), ["CHARMOVE", "CHARSTOP", "CHARPOSITION"])
        self.assertEqual(self.client.my_cell(), (1, 1))

    def test_stop_timeout_requests_position_and_does_not_guess_arrival(self):
        moved = {"result": 140, "path": "333", "finish": {"x": 4, "y": 1}}
        with patch.object(self.client, "wait", side_effect=[moved, TimeoutError]):
            self.assertFalse(travel.walk_to(self.bot, (4, 1), stop_next_to=False))
        self.assertEqual(self.sent(), ["CHARMOVE", "CHARSTOP", "CHARPOSITION"])
        self.assertEqual(self.client.my_cell(), (1, 1))

    def test_confirmed_walk_reports_arrival(self):
        self.packets(("CHARMOVE", {"result": 140, "path": "333", "finish": {"x": 4, "y": 1}}),
                     ("CHARSTOP", {"result": 150}))
        self.assertTrue(travel.walk_to(self.bot, (4, 1), stop_next_to=False))
        self.assertEqual(self.client.my_cell(), (4, 1))

    def test_old_placement_countdown_does_not_prevent_future_world_walks(self):
        self.client.place_left = 4
        self.packets(("CHARMOVE", {"result": 140, "path": "333", "finish": {"x": 4, "y": 1}}),
                     ("CHARSTOP", {"result": 150}))
        self.assertTrue(travel.walk_to(self.bot, (4, 1), stop_next_to=False))

    def test_interaction_timeout_is_unknown(self):
        with patch.object(self.client, "until", return_value=False):
            self.assertIsNone(travel.touch(self.bot, "npc-5"))
        self.assertEqual(self.sent(), ["INTERACT"])

    def test_dialog_is_a_success_without_an_interact_ack(self):
        def dialog(_done, _timeout):
            self.client.absorb("DIALOGSTART", {"opp_id": "npc-5"})
            return _done()

        with patch.object(self.client, "until", side_effect=dialog):
            self.assertEqual(travel.touch(self.bot, "npc-5"), 0)
        self.assertFalse(self.client.handlers.get("DIALOGSTART"))

    def test_idle_placement_counter_is_not_a_new_interaction(self):
        self.client.place_left = 4
        with patch.object(self.client, "until", side_effect=lambda done, _: done()):
            self.assertIsNone(travel.touch(self.bot, "npc-5"))
        self.assertEqual(self.sent(), ["INTERACT"])

    def test_nearby_walk_choices_exclude_occupied_cells(self):
        self.bot.field.property = {(3, 1): 2, (4, 1): 2, (4, 2): 0}
        self.client.remember_object({"id": "person-8", "obj_class": "person", "x": 3, "y": 1})
        self.assertEqual(travel.free_cells_near(self.bot, 2, 4), [(4, 1)])

    def test_interrupted_interaction_sends_nothing(self):
        self.bot.linger.return_value = False
        with patch.object(self.client, "until", return_value=False):
            self.assertIsNone(travel.touch(self.bot, "npc-5"))
        self.assertEqual(self.sent(), [])

    def test_transition_does_not_retry_after_failed_walk_to_door(self):
        self.bot.until = Mock(return_value=False)
        with (patch.object(travel, "walk_to", side_effect=(True, False)),
              patch.object(travel, "touch", return_value=travel.TOO_FAR) as interact):
            self.assertFalse(travel.use_exit(self.bot, "exit-5", (4, 1)))
        interact.assert_called_once()

    def test_transition_accepts_room_event_when_interact_ack_is_missing(self):
        def change_room(_bot, _oid):
            self.bot.room_id = 8

        self.bot.until = Mock(side_effect=lambda done, _: done())
        with (patch.object(travel, "walk_to", return_value=True),
              patch.object(travel, "touch", side_effect=change_room) as interact):
            self.assertTrue(travel.use_exit(self.bot, "exit-5", (4, 1)))
        interact.assert_called_once()

    def test_same_room_id_in_another_format_does_not_prove_transition(self):
        self.bot.until = Mock(side_effect=lambda done, _: done())

        def refresh_room(_bot, _oid):
            self.bot.room_id = "7"

        with (patch.object(travel, "walk_to", return_value=True),
              patch.object(travel, "touch", side_effect=refresh_room) as interact):
            self.assertFalse(travel.use_exit(self.bot, "exit-5", (4, 1)))
        interact.assert_called_once()

    def test_game_does_not_need_an_atlas_if_already_in_destination(self):
        with patch.object(travel.atlas, "load") as load:
            self.assertTrue(travel.go_to(self.bot, "7"))
        load.assert_not_called()
