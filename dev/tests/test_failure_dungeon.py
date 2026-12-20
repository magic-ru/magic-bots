import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from magic_bots.activities.dungeon import ALONE_OUT, Dungeon
from magic_bots.activities.party import Party
from magic_bots.atlas import Atlas
from magic_bots.client import Client


WORLD = "noob_dungeon"


class FixtureClock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FixtureConnection:
    def __init__(self, clock):
        self.clock = clock
        self.sent = []
        self.pending = []
        self.responses = {}

    def send(self, kind, params):
        self.sent.append((kind, params or {}))
        tag = str(len(self.sent))
        if kind in self.responses:
            response, data = self.responses[kind]
            self.pending.append((response, {**data, "tag": tag}))
        return {"tag": tag}

    def poll(self, timeout):
        packets, self.pending = self.pending, []
        if not packets:
            self.clock.advance(max(0.01, timeout))
        return packets


class DungeonFailureTests(unittest.TestCase):
    def setUp(self):
        self.clock = FixtureClock()
        clock = patch("magic_bots.activities.dungeon.time.monotonic", self.clock)
        clock.start()
        self.addCleanup(clock.stop)
        self.plan = {"name": "Пещера", "from": 10, "first": 20,
                     "boss": {"id": "incubator-boss", "room": 22}}
        self.chart = Atlas({"rooms": {
            "9": {"name": "Тропа"},
            "10": {"name": "Вход", "gates": [{"id": "instanceentrance-1", "world": WORLD, "at": [1, 2]}]},
            "20": {"world": WORLD, "name": "Привал"},
            "21": {"world": WORLD, "name": "Зал"},
            "22": {"world": WORLD, "name": "Босс"},
        }, "dungeons": {WORLD: self.plan}})
        self.client = Client("test-bot", "fixture", "127.0.0.1", 1)
        self.connection = FixtureConnection(self.clock)
        self.client.conn = self.connection
        self.client.until = self.until
        self.client.uid = "7"
        self.client.cell = (1, 1)
        self.client.stats = {"level": 5, "hp": 100, "max_hp": 100}
        self.party = Party()
        self.bot = SimpleNamespace(
            login="test-bot", room_id=10, client=self.client, underground=False,
            waiting=None, say=Mock(), linger=Mock(return_value=True), stopping=Mock(return_value=False),
            shared={"party": self.party, "ours": {"test-bot": "7", "friend": "8"}},
            human=SimpleNamespace(chat=False),
        )
        self.dungeon = Dungeon()
        self.dungeon.settled = 10
        self.set_room(10)

    def until(self, ready, seconds):
        if not ready():
            self.client._receive(0)
        return ready()

    def set_room(self, room, objects=(), **data):
        self.bot.room_id = room
        self.client.absorb("GETROOM", {"room": {"room_id": room, "objects": list(objects), **data}})

    def group(self, *members, leader="7"):
        self.client.absorb("GROUPINFO", {
            "leader": "person-" + leader,
            "members": [{"id": "person-" + uid} for uid in members],
        })

    def invite(self, uid="8"):
        data = {"name": "Свой"}
        if uid is not None:
            data["id"] = "person-" + uid
        self.client.absorb("JOINCONFIRMSHOW", data)

    def commands(self, kind):
        return [data for sent, data in self.connection.sent if sent == kind]

    def wait_at_gate(self):
        self.party.wait(self.bot.login, self.client.uid, WORLD)
        self.party.wait("friend", "8", WORLD)

    def raid(self):
        return self.dungeon.raid(self.bot, self.chart, self.plan)

    def gather(self):
        return self.dungeon.gather(self.bot, self.chart, self.plan)

    def test_missing_atlas_backs_off(self):
        with patch("magic_bots.activities.dungeon.atlas.load", return_value=Atlas()):
            self.assertEqual(self.dungeon.step(self.bot), 600.0)
        self.assertEqual(self.connection.sent, [])

    def test_missing_dungeon_plan_backs_off(self):
        self.chart.dungeons.clear()
        with patch("magic_bots.activities.dungeon.atlas.load", return_value=self.chart):
            self.assertEqual(self.dungeon.step(self.bot), 600.0)

    def test_unknown_room_does_not_count_as_a_raid_exit(self):
        self.dungeon.inside = True
        self.group("7", "8")
        self.client.room = {}
        self.bot.room_id = None
        with patch("magic_bots.activities.dungeon.atlas.load", return_value=self.chart):
            self.assertEqual(self.dungeon.step(self.bot), 2.0)
        self.assertTrue(self.dungeon.inside)
        self.assertEqual(self.client.in_group(), ["7", "8"])
        self.assertTrue(self.commands("GETROOM"))
        self.assertFalse(self.commands("LEAVEGROUP"))

    def test_stale_full_room_cannot_start_dungeon_actions(self):
        self.bot.room_id = 20
        with patch("magic_bots.activities.dungeon.atlas.load", return_value=self.chart):
            self.assertEqual(self.dungeon.step(self.bot), 2.0)
        self.assertFalse(self.bot.underground)
        self.assertTrue(self.commands("GETROOM"))

    def test_world_room_flag_prevents_false_inside_status(self):
        self.set_room(20, instance=0)
        self.assertFalse(self.dungeon.deep(self.bot, self.chart))

    def test_unreachable_entrance_retries_after_releasing_recruitment(self):
        self.wait_at_gate()
        self.set_room(9)
        with patch("magic_bots.activities.dungeon.travel.go_to", return_value=False):
            self.assertEqual(self.gather(), 15)
        self.assertEqual(self.party.mates("friend"), [])

    def test_ineligible_level_does_not_leave_a_waiting_candidate(self):
        self.wait_at_gate()
        self.client.stats["level"] = 2
        self.assertEqual(self.gather(), 600.0)
        self.assertEqual(self.party.mates("friend"), [])

    def test_post_raid_cooldown_does_not_leave_a_waiting_candidate(self):
        self.wait_at_gate()
        self.dungeon.rested = self.clock.now + 12
        self.assertEqual(self.gather(), 12.0)
        self.assertEqual(self.party.mates("friend"), [])

    def test_overlapping_invitation_is_preserved_through_pause(self):
        self.invite("8")
        self.bot.linger.side_effect = lambda _: self.invite("9")
        self.assertFalse(self.dungeon.take_invite(self.bot))
        self.assertEqual(self.client.invited["uid"], "9")
        self.assertFalse(self.commands("JOINCONFIRMANSWER"))

    def test_repeated_invite_from_same_leader_is_answered_once(self):
        self.invite("8")
        self.bot.linger.side_effect = lambda _: self.invite("8")
        self.assertTrue(self.dungeon.take_invite(self.bot))
        self.assertEqual(self.commands("JOINCONFIRMANSWER"), [{"id": "person-8", "answer": "yes"}])

    def test_invite_without_identifier_is_ignored(self):
        self.invite(None)
        self.assertFalse(self.dungeon.take_invite(self.bot))
        self.assertFalse(self.commands("JOINCONFIRMANSWER"))

    def test_self_invite_is_ignored(self):
        self.invite("7")
        self.assertFalse(self.dungeon.take_invite(self.bot))
        self.assertFalse(self.commands("JOINCONFIRMANSWER"))

    def test_live_invitation_does_not_change_an_existing_group(self):
        self.group("7", "9", leader="9")
        self.invite("8")
        self.assertFalse(self.dungeon.take_invite(self.bot))
        self.assertEqual(self.client.in_group(), ["7", "9"])
        self.assertFalse(self.commands("JOINCONFIRMANSWER"))

    def test_invitation_interrupted_by_stop(self):
        self.invite()
        self.bot.linger.side_effect = lambda _: self.bot.stopping.configure_mock(return_value=True)
        self.assertFalse(self.dungeon.take_invite(self.bot))
        self.assertFalse(self.commands("JOINCONFIRMANSWER"))

    def test_invitation_interrupted_by_battle(self):
        self.invite()
        self.bot.linger.side_effect = lambda _: self.client.absorb("STARTFIGHT", {})
        self.assertFalse(self.dungeon.take_invite(self.bot))
        self.assertFalse(self.commands("JOINCONFIRMANSWER"))

    def test_invitation_interrupted_by_teleport(self):
        self.invite()
        self.bot.linger.side_effect = lambda _: self.set_room(9)
        self.assertFalse(self.dungeon.take_invite(self.bot))
        self.assertFalse(self.commands("JOINCONFIRMANSWER"))

    def test_pending_arena_transfer_blocks_dungeon_start(self):
        self.bot.waiting = "перенос на арену"
        self.assertFalse(self.dungeon.allowed(self.bot))

    def test_silent_accepted_invitation_does_not_start_own_recruitment(self):
        self.wait_at_gate()
        self.invite("9")
        self.client.until = Mock(return_value=False)
        self.assertEqual(self.gather(), 3.0)
        self.assertEqual(len(self.commands("JOINCONFIRMANSWER")), 1)
        self.assertFalse(self.commands("INVITEGROUP"))

    def test_group_confirmation_completes_invite_step(self):
        self.invite()
        def wait(predicate, _):
            self.group("8", "7", leader="8")
            return predicate()

        self.client.until = wait
        self.assertTrue(self.dungeon.take_invite(self.bot))
        self.assertEqual(self.client.in_group(), ["8", "7"])
        self.assertEqual(self.commands("JOINCONFIRMANSWER"), [{"id": "person-8", "answer": "yes"}])
        self.assertFalse(self.commands("GETGROUPINFO"))

    def test_failed_step_aside_can_retry_when_passage_clears(self):
        self.dungeon.settled = None
        with patch("magic_bots.activities.dungeon.travel.step_aside", side_effect=[False, True]) as step:
            self.dungeon.settle(self.bot)
            self.dungeon.settle(self.bot)
            self.dungeon.settle(self.bot)
        self.assertEqual(step.call_count, 2)

    def test_missing_gate_has_bounded_backoff(self):
        self.chart.rooms["10"]["gates"].clear()
        self.assertEqual(self.dungeon.enter(self.bot, self.chart, self.plan), 600.0)

    def test_unrelated_room_change_does_not_start_raid_clock(self):
        def wrong_door(*_):
            self.set_room(9)
            return True

        with patch("magic_bots.activities.dungeon.travel.use_exit", side_effect=wrong_door):
            self.assertEqual(self.dungeon.enter(self.bot, self.chart, self.plan), 20.0)
        self.assertEqual(self.dungeon.since, 0.0)

    def test_confirmation_of_right_room_starts_raid_clock(self):
        def right_door(*_):
            self.set_room(20, instance=1)
            return True

        with patch("magic_bots.activities.dungeon.travel.use_exit", side_effect=right_door):
            self.assertEqual(self.dungeon.enter(self.bot, self.chart, self.plan), 3.0)
        self.assertEqual(self.dungeon.since, self.clock.now)

    def test_return_clears_flags_and_starts_configured_cooldown(self):
        self.wait_at_gate()
        self.group("7", "8")
        self.bot.underground = self.dungeon.inside = self.dungeon.finished = True
        self.dungeon.since = self.dungeon.solo = self.clock.now - 10
        self.dungeon.ready = 20
        self.dungeon.pending_invite = "8"
        self.dungeon.skip.add("mob-9")
        self.dungeon.options["again"] = 12

        self.assertEqual(self.dungeon.came_back(self.bot), 12.0)
        self.assertFalse(self.bot.underground)
        self.assertEqual(self.dungeon.rested, self.clock.now + 12)
        self.assertEqual(self.dungeon.since, 0.0)
        self.assertEqual(self.dungeon.solo, 0.0)
        self.assertIsNone(self.dungeon.ready)
        self.assertIsNone(self.dungeon.pending_invite)
        self.assertEqual(self.dungeon.skip, set())
        self.assertEqual(self.commands("LEAVEGROUP"), [{}])
        self.assertEqual(self.party.mates("friend"), [])

    def test_dungeon_deadline_expires_without_a_new_room(self):
        self.set_room(20)
        self.dungeon.options["minutes"] = 1
        self.dungeon.since = self.clock.now - 61
        with patch.object(self.dungeon, "leave", return_value=10) as leave:
            self.assertEqual(self.raid(), 10)
        leave.assert_called_once()

    def test_lost_group_asks_for_server_snapshot_before_turning_back(self):
        self.set_room(20)
        with patch.object(self.dungeon, "leave") as leave:
            self.assertEqual(self.raid(), 2.0)
        self.assertEqual(self.commands("GETGROUPINFO"), [{}])
        leave.assert_not_called()

    def test_unrecovered_group_exits_after_grace_period(self):
        self.set_room(20)
        self.dungeon.solo = self.clock.now - ALONE_OUT - 1
        with patch.object(self.dungeon, "leave", return_value=10) as leave:
            self.assertEqual(self.raid(), 10)
        leave.assert_called_once()

    def test_dead_character_waits_for_confirmed_revival(self):
        self.set_room(20)
        self.client.stats["hp"] = 0
        self.client.refresh_self = Mock()
        with patch.object(self.dungeon, "mend") as mend, patch.object(self.dungeon, "leave") as leave:
            self.assertEqual(self.raid(), 2.0)
        mend.assert_not_called()
        leave.assert_not_called()
        self.client.refresh_self.assert_called_once()

    def test_refused_rest_does_not_report_healing(self):
        self.set_room(20)
        self.dungeon.hungry = False
        self.client.stats["hp"] = 40
        self.connection.responses["CHARREST"] = ("CHARREST", {"result": 341})
        self.client.until = lambda ready, seconds: (self.client._receive(0), ready())[1]
        self.client.refresh_self = Mock()
        self.assertEqual(self.dungeon.mend(self.bot, self.chart, self.plan), 2.0)
        self.assertFalse(self.client.resting)
        self.assertNotIn("лечусь", self.bot.doing)

    def test_stale_consumable_is_not_reused_when_inventory_times_out(self):
        self.dungeon.options["snack"] = "Еда"
        self.client.items = [{"name": "Еда", "item_id": "old"}]
        self.client.until = Mock(return_value=False)
        self.client.refresh_self = Mock()
        self.assertFalse(self.dungeon.eat(self.bot))
        self.assertFalse(self.commands("ITEMUSE"))

    def test_fresh_consumable_snapshot_replaces_cached_item_id(self):
        self.dungeon.options["snack"] = "Еда"
        self.client.items = [{"name": "Еда", "item_id": "old"}]
        self.connection.responses["INVENTORY_USABLE"] = (
            "INVENTORY_USABLE", {"result": 250, "items": [{"name": "Еда", "item_id": "fresh"}]},
        )
        self.connection.responses["ITEMUSE"] = ("ITEMUSE", {"result": 370})
        self.client.until = lambda ready, seconds: ready() or (self.client._receive(0), ready())[1]
        self.client.refresh_self = Mock()
        self.assertTrue(self.dungeon.eat(self.bot))
        self.assertEqual(self.commands("ITEMUSE"), [{"item_id": "fresh"}])

    def test_refused_inventory_does_not_use_cached_consumer_item(self):
        self.dungeon.options["snack"] = "Еда"
        self.client.items = [{"name": "Еда", "item_id": "old"}]
        self.connection.responses["INVENTORY_USABLE"] = ("INVENTORY_USABLE", {"result": 251})
        self.client.until = Mock(return_value=False)
        self.client.refresh_self = Mock()
        self.assertFalse(self.dungeon.eat(self.bot))
        self.assertFalse(self.commands("ITEMUSE"))

    def test_uncertain_consumption_does_not_repeat_item_use(self):
        self.dungeon.options["snack"] = "Еда"
        self.client.stats["hp"] = 20
        self.connection.responses["INVENTORY_USABLE"] = (
            "INVENTORY_USABLE", {"result": 250, "items": [{"name": "Еда", "item_id": "food"}]},
        )
        self.client.refresh_self = Mock()
        self.assertFalse(self.dungeon.eat(self.bot))
        self.assertFalse(self.dungeon.eat(self.bot))
        self.assertEqual(self.commands("ITEMUSE"), [{"item_id": "food"}])

    def test_consumable_snapshot_after_teleport_does_not_start_healing(self):
        self.dungeon.options["snack"] = "Еда"
        self.set_room(20)
        self.client.stats["hp"] = 20
        self.connection.responses["INVENTORY_USABLE"] = (
            "INVENTORY_USABLE", {"result": 250, "items": [{"name": "Еда", "item_id": "food"}]},
        )
        self.client.on("INVENTORY_USABLE", lambda data: self.set_room(9))
        with patch("magic_bots.activities.dungeon.travel.go_to") as go_to:
            self.assertEqual(self.dungeon.mend(self.bot, self.chart, self.plan), 2.0)
        self.assertFalse(self.commands("ITEMUSE"))
        self.assertFalse(self.commands("CHARREST"))
        go_to.assert_not_called()

    def test_temporary_range_error_does_not_blacklist_guard(self):
        self.dungeon.options["size"] = 1
        self.set_room(21, [{"id": "mob-3", "obj_class": "mob", "x": 2, "y": 2}])
        with patch("magic_bots.activities.dungeon.travel.attack", side_effect=[161, 0]) as attack:
            self.raid()
            self.raid()
        self.assertEqual(attack.call_count, 2)

    def test_untouchable_guard_is_skipped(self):
        self.dungeon.options["size"] = 1
        self.set_room(21, [{"id": "mob-3", "obj_class": "mob", "x": 2, "y": 2}])
        with patch("magic_bots.activities.dungeon.travel.attack", return_value=162) as attack:
            self.raid()
            self.raid()
        self.assertEqual(attack.call_count, 1)

    def test_old_boss_marker_does_not_finish_a_new_run(self):
        self.party.mark_beaten(self.dungeon.band(self.bot))
        self.clock.advance(10)
        self.dungeon.since = self.clock.now
        self.assertFalse(self.dungeon.beaten(self.bot, self.plan))

    def test_boss_marker_stays_with_its_own_dungeon(self):
        self.group("7", "8")
        self.party.mark_beaten(self.dungeon.band(self.bot))
        different = Dungeon({"world": "another-cave"})
        self.assertFalse(different.beaten(self.bot, self.plan))

    def test_confirmed_group_id_keeps_marker_after_leader_change(self):
        self.client.char["group"] = {"group_id": 41}
        self.group("7", "8", "9")
        self.party.mark_beaten(self.dungeon.band(self.bot))
        self.group("7", "8", leader="8")
        self.assertTrue(self.dungeon.beaten(self.bot, self.plan))

    def test_finished_run_prefers_visible_exit_to_healing(self):
        self.dungeon.options["size"] = 1
        self.dungeon.finished = True
        self.client.stats["hp"] = 25
        self.set_room(22, [{"id": "incubator-boss", "obj_class": "exit", "x": 1, "y": 2}])
        with patch("magic_bots.activities.dungeon.travel.use_exit") as use_exit, patch.object(self.dungeon, "mend") as mend:
            self.assertEqual(self.raid(), 3.0)
        use_exit.assert_called_once_with(self.bot, "incubator-boss", (1, 2), "наружу")
        mend.assert_not_called()

    def test_missing_exit_and_failed_route_back_off(self):
        self.set_room(21)
        with patch("magic_bots.activities.dungeon.travel.go_to", return_value=False) as go_to:
            self.assertEqual(self.dungeon.leave(self.bot, "", self.chart, self.plan), 10.0)
        go_to.assert_called_once_with(self.bot, 20, self.chart)

    def test_empty_room_without_guard_or_exit_waits(self):
        self.dungeon.options["size"] = 1
        self.set_room(21)
        self.assertEqual(self.raid(), 8.0)
        self.assertEqual(self.bot.doing, "жду стража")


class PartyFailureTests(unittest.TestCase):
    def setUp(self):
        self.party = Party()
        self.clock = FixtureClock()
        clock = patch("magic_bots.activities.party.time.monotonic", self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def test_waiter_who_stopped_updating_is_no_longer_a_candidate(self):
        self.party.wait("leader", "7", WORLD)
        self.party.wait("guest", "8", WORLD)
        self.clock.advance(40)
        self.party.wait("leader", "7", WORLD)
        self.assertEqual(self.party.mates("leader"), [])

    def test_active_recruiter_yields_after_disconnect(self):
        self.party.wait("leader", "7", WORLD)
        self.party.wait("guest", "8", WORLD)
        self.assertTrue(self.party.calling("leader"))
        self.assertFalse(self.party.calling("guest"))
        self.party.gone("leader")
        self.assertTrue(self.party.calling("guest"))

    def test_recruiting_lease_expires_when_leader_cannot_update_it(self):
        self.party.wait("leader", "7", WORLD)
        self.party.wait("guest", "8", WORLD)
        self.party.calling("leader")
        self.clock.advance(16)
        self.party.wait("guest", "8", WORLD)
        self.assertTrue(self.party.calling("guest"))

    def test_completion_marker_expires_on_read(self):
        self.party.mark_beaten("group", keep=5.0)
        self.clock.advance(6)
        self.assertFalse(self.party.is_beaten("group"))

    def test_new_completion_does_not_shorten_another_raid_marker(self):
        self.party.mark_beaten("longer", keep=30.0)
        self.clock.advance(6)
        self.party.mark_beaten("shorter", keep=5.0)
        self.assertTrue(self.party.is_beaten("longer"))
