import threading
import unittest
from unittest.mock import Mock, patch

from magic_bots.bot import Bot
from magic_bots.client import Client, ServerError
from magic_bots.fleet import Fleet
from magic_bots.human import Human


class Clock:
    def __init__(self):
        self.elapsed = 100.0
        self.wall = 1000.0

    def monotonic(self):
        return self.elapsed

    def time(self):
        return self.wall

    def advance(self, seconds):
        self.elapsed += seconds
        self.wall += seconds


class Worker:
    def __init__(self, login, name=None):
        self.login = login
        self.name = name or login
        self.halt = threading.Event()
        self.started = threading.Event()
        self.released = threading.Event()
        self.stop = None
        self.starts = 0
        self.closed = False

    def run(self, minutes):
        self.starts += 1
        self.started.set()
        self.released.wait(3)

    def forget(self):
        pass

    def close(self):
        self.closed = True
        self.released.set()

    def state(self):
        return {"name": self.name}


class FleetFailureTest(unittest.TestCase):
    def queue(self):
        first, queued = Worker("first"), Worker("queued")
        fleet = Fleet({"humanize": {"on": False}, "start_pause": 0})
        fleet.build = Mock(return_value=[(first, 0), (queued, 0)])
        paused, proceed = threading.Event(), threading.Event()
        self.addCleanup(fleet.stop, timeout=1)
        self.addCleanup(queued.released.set)
        self.addCleanup(first.released.set)
        self.addCleanup(proceed.set)

        def wait_between_bots(*args):
            paused.set()
            proceed.wait(3)
            return 0

        pause = patch.object(Human, "pause", side_effect=wait_between_bots)
        pause.start()
        self.addCleanup(pause.stop)
        self.assertTrue(fleet.start())
        self.assertTrue(paused.wait(2))
        return fleet, first, queued, proceed

    def test_stop_a_bot_still_waiting_in_the_launcher(self):
        fleet, _, queued, proceed = self.queue()
        self.assertTrue(fleet.halt_bot(queued.login)[0])
        proceed.set()
        fleet.launcher.join(2)
        self.assertFalse(fleet.launcher.is_alive())
        self.assertFalse(queued.started.is_set())

    def test_repeat_pending_stop_does_not_change_the_queue(self):
        fleet, first, queued, proceed = self.queue()
        self.assertTrue(fleet.halt_bot(queued.login)[0])
        self.assertFalse(fleet.halt_bot(queued.login)[0])
        proceed.set()
        fleet.launcher.join(2)
        self.assertFalse(queued.started.is_set())
        self.assertTrue(fleet.alive(first.login))

    def test_manual_start_reverses_pending_stop_before_launcher_reaches_bot(self):
        fleet, _, queued, proceed = self.queue()
        self.assertTrue(fleet.halt_bot(queued.login)[0])
        self.assertTrue(fleet.wake_bot(queued.login)[0])
        self.assertTrue(queued.started.wait(2))
        proceed.set()
        fleet.launcher.join(2)
        self.assertEqual(queued.starts, 1)

    def test_manual_start_after_launcher_skips_cancelled_bot(self):
        fleet, _, queued, proceed = self.queue()
        self.assertTrue(fleet.halt_bot(queued.login)[0])
        proceed.set()
        fleet.launcher.join(2)
        self.assertFalse(queued.started.is_set())
        self.assertTrue(fleet.wake_bot(queued.login)[0])
        self.assertTrue(queued.started.wait(2))
        self.assertEqual(queued.starts, 1)

    def test_global_stop_cannot_leave_later_bots_running(self):
        fleet, first, queued, proceed = self.queue()
        self.assertTrue(fleet.stop(background=True))
        proceed.set()
        first.released.set()
        fleet.launcher.join(2)
        fleet.crew[first.login].join(2)
        self.assertFalse(queued.started.is_set())
        self.assertFalse(fleet.running())

    def test_reject_second_fleet_start_while_first_is_launching(self):
        fleet, _, _, _ = self.queue()
        self.assertFalse(fleet.start())
        fleet.build.assert_called_once()

    def test_explicit_manual_retry_after_rejection_reuses_fleet_slot(self):
        fleet = Fleet()
        rejected = Worker("rejected")
        fleet.plan = [(rejected, 0)]
        fleet.rejected.add(rejected.login)
        self.addCleanup(fleet.stop, timeout=1)
        self.addCleanup(rejected.released.set)
        ok, _ = fleet.wake_bot(rejected.login)
        self.assertTrue(ok)
        self.assertTrue(rejected.started.wait(2))
        self.assertEqual(list(fleet.crew), [rejected.login])

    def test_global_start_skips_reserved_and_rejected_accounts(self):
        fleet = Fleet({"skip": ["reserved"], "squads": [{"count": 3}]})
        fleet.rejected.add("rejected")
        pairs = [(login, "fixture") for login in ("reserved", "rejected", "available")]
        with patch("magic_bots.fleet.accounts.load", return_value=pairs):
            plan = fleet.build()
        self.assertEqual([bot.login for bot, _ in plan], ["available"])

    def test_snapshot_uses_rows_and_running_from_same_fleet_after_restart(self):
        fleet = Fleet({"humanize": {"on": False}, "start_pause": 0})
        previous, current = Worker("same", "previous"), Worker("same", "current")
        fleet.plan = [(previous, 0)]
        fleet.build = Mock(return_value=[(current, 0)])
        self.addCleanup(fleet.stop, timeout=1)
        self.addCleanup(current.released.set)

        def switch_generations():
            self.assertTrue(fleet.start())
            self.assertTrue(current.started.wait(2))
            fleet.launcher.join(2)
            return {"name": "previous"}

        previous.state = switch_generations
        self.assertEqual(fleet.state(), {"running": False, "bots": [{"name": "previous", "alive": False}]})
        self.assertEqual(fleet.state(), {"running": True, "bots": [{"name": "current", "alive": True}]})

    def test_failed_build_preserves_previous_plan(self):
        fleet = Fleet()
        previous = Worker("previous")
        fleet.plan = [(previous, 0)]
        fleet.build = Mock(side_effect=RuntimeError("no accounts"))
        with self.assertRaises(RuntimeError):
            fleet.start()
        self.assertEqual(fleet.plan, [(previous, 0)])
        self.assertFalse(fleet.running())


class BotFailureTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        clock_patch = patch("magic_bots.bot.time", self.clock)
        clock_patch.start()
        self.addCleanup(clock_patch.stop)

    def bot(self, *activities):
        bot = Bot("fixture", "fixture", list(activities), stop=threading.Event())
        bot.say = Mock()
        return bot

    def activity(self, *, urgent=False):
        return Mock(name="fixture-activity", allowed=Mock(return_value=True),
                    urgent=Mock(return_value=urgent), every=2.0, step=Mock(return_value=None))

    def client(self, *, room=True):
        client = Mock()
        client.stats = {}
        client.uid = "7"
        client.fight = client.my_turn = False
        client.things.return_value = []
        client.connect.return_value = {"name": "Fixture", "stats": {"hp": 50, "max_hp": 50}}
        client.ask_room.return_value = room
        return client

    def test_scheduler_stops_before_action_when_cancelled_during_pump(self):
        for event, urgent in (("halt", False), ("halt", True), ("stop", False), ("stop", True)):
            with self.subTest(event=event, urgent=urgent):
                activity = self.activity(urgent=urgent)
                bot = self.bot(activity)
                bot.client = self.client()
                bot.client.pump.side_effect = lambda _: getattr(bot, event).set()
                bot.live(float("inf"))
                activity.step.assert_not_called()

    def test_scheduler_run_limit_expires_in_pump_before_action(self):
        for urgent in (False, True):
            with self.subTest(urgent=urgent):
                self.clock.elapsed = self.clock.wall = 100.0
                activity = self.activity(urgent=urgent)
                bot = self.bot(activity)
                bot.client = self.client()
                bot.client.pump.side_effect = lambda _: self.clock.advance(1.0)
                bot.live(100.5)
                activity.step.assert_not_called()

    def test_run_limit_tracks_elapsed_time_across_wall_clock_adjustments(self):
        for jump in (-3600, 3600):
            with self.subTest(wall_clock_adjustment=jump):
                activity = self.activity()
                bot = self.bot(activity)
                client = self.client()
                self.clock.elapsed, self.clock.wall = 100.0, 1000.0

                def pump(_):
                    self.clock.advance(30)
                    if client.pump.call_count == 1:
                        self.clock.wall += jump
                    if client.pump.call_count == 3:
                        bot.halt.set()

                client.pump.side_effect = pump
                with patch("magic_bots.bot.Client", return_value=client):
                    bot.run(minutes=1)
                self.assertEqual(client.pump.call_count, 2)
                activity.step.assert_called_once_with(bot)

    def test_already_stopped_bot_does_not_poll_during_waits(self):
        for method in ("until", "rest", "linger"):
            with self.subTest(wait=method):
                bot = self.bot()
                bot.client = self.client()
                bot.stop.set()
                if method == "until":
                    result = bot.until(lambda: False, 1)
                elif method == "rest":
                    result = bot.rest(1)
                else:
                    bot.human.pause = Mock(return_value=0)
                    result = bot.linger("turn")
                self.assertFalse(result)
                bot.client.pump.assert_not_called()

    def test_finished_wait_result_wins_when_already_observed(self):
        bot = self.bot()
        bot.client = self.client()
        bot.halt.set()
        self.assertTrue(bot.until(lambda: True, 1))
        bot.client.pump.assert_not_called()

    def test_zero_delay_stops_when_pump_sets_halt(self):
        bot = self.bot()
        bot.client = self.client()
        bot.human.pause = Mock(return_value=0)
        bot.client.pump.side_effect = lambda _: bot.halt.set()
        self.assertFalse(bot.linger("turn"))

    def test_stop_during_connection_prevents_world_queries_and_activity_start(self):
        for event in ("halt", "stop"):
            with self.subTest(event=event):
                activity = self.activity()
                bot = self.bot(activity)
                client = self.client()

                def connect():
                    getattr(bot, event).set()
                    return {"name": "Fixture"}

                client.connect.side_effect = connect
                with patch("magic_bots.bot.Client", return_value=client):
                    bot.run()
                client.ask_group.assert_not_called()
                client.ask_room.assert_not_called()
                activity.start.assert_not_called()
                activity.finish.assert_not_called()
                activity.reset.assert_not_called()
                client.close.assert_called_once()

    def test_stop_during_first_activity_does_not_start_the_next(self):
        first, later = self.activity(), self.activity()
        bot = self.bot(first, later)
        first.start.side_effect = lambda _: bot.halt.set()
        client = self.client()
        with patch("magic_bots.bot.Client", return_value=client):
            bot.run()
        first.finish.assert_called_once_with(bot)
        first.reset.assert_called_once_with(bot)
        later.start.assert_not_called()
        later.finish.assert_not_called()
        later.reset.assert_not_called()
        client.pump.assert_not_called()

    def test_expired_run_budget_during_login_does_not_start_activities(self):
        activity = self.activity()
        bot = self.bot(activity)
        client = self.client()

        def connect():
            self.clock.advance(61)
            return {"name": "Fixture"}

        client.connect.side_effect = connect
        with patch("magic_bots.bot.Client", return_value=client):
            bot.run(minutes=1)
        activity.start.assert_not_called()
        client.pump.assert_not_called()
        client.close.assert_called_once()

    def test_abort_after_group_query_before_room_query(self):
        bot = self.bot()
        client = self.client()
        client.ask_group.side_effect = bot.halt.set
        with patch("magic_bots.bot.Client", return_value=client):
            bot.run()
        client.ask_room.assert_not_called()
        client.close.assert_called_once()

    def test_initial_room_timeout_leaves_activities_unstarted(self):
        activity = self.activity()
        bot = self.bot(activity)
        client = self.client(room=False)
        with patch("magic_bots.bot.Client", return_value=client):
            with self.assertRaises(TimeoutError):
                bot.enter()
        activity.start.assert_not_called()

    def test_initial_room_timeout_keeps_authoritative_unsolicited_snapshot(self):
        activity = self.activity()
        bot = self.bot(activity)
        client = self.client(room=False)
        client.my_cell.return_value = (1, 0)

        def room_push():
            client.room = {"room_id": 7, "name": "Current", "map": "2"}
            bot.on_room(client.room)
            return False

        client.ask_room.side_effect = room_push
        with patch("magic_bots.bot.Client", return_value=client):
            bot.enter()
        activity.start.assert_called_once_with(bot)
        self.assertEqual(bot.room_id, 7)

    def test_only_accepted_room_events_update_navigation_and_log(self):
        bot = self.bot()
        client = Client("fixture", "fixture", "127.0.0.1", 1)
        client.refresh_self = Mock()
        client.cell = (1, 0)
        client.room = {"room_id": 1, "name": "Current", "map": "2:37"}
        bot.client = client
        bot.on_room({"room": client.room})
        bot.on_room({"room": {"room_id": 2, "objects": "broken"}})

        self.assertEqual((bot.room_id, bot.room_name, bot.field.width), (1, "Current", 37))
        bot.say.assert_called_once()
        self.assertIn("Current", bot.say.call_args.args[0])

    def test_fresh_stats_from_login_survive_older_character_list(self):
        bot = self.bot()
        client = self.client()
        client.stats = {"hp": 19, "ap": 3}
        with patch("magic_bots.bot.Client", return_value=client):
            bot.enter()
        self.assertEqual(client.stats, {"hp": 19, "ap": 3, "max_hp": 50})

    def test_partial_activity_start_resets_only_attempted_activities(self):
        first, failing, unrelated = self.activity(), self.activity(), self.activity()
        bot = self.bot(first, failing, unrelated)
        client = self.client()

        def fail(_):
            bot.halt.set()
            raise ConnectionError("interrupted during initialization")

        failing.start.side_effect = fail
        with patch("magic_bots.bot.Client", return_value=client):
            bot.run()
        first.reset.assert_called_once_with(bot)
        failing.reset.assert_called_once_with(bot)
        unrelated.reset.assert_not_called()
        first.finish.assert_not_called()
        client.close.assert_called_once()

    def test_fatal_login_status_and_session_cleanup(self):
        for error in ("AuthenticationFailed", "LoginFailed", "NoChars"):
            with self.subTest(server_error=error):
                bot = self.bot()
                bot.shared["ours"] = {bot.login: "old", "teammate": "other"}
                bot.room_id, bot.room_name = 6, "Previous"
                client = self.client()
                client.connect.side_effect = ServerError(error)
                with patch("magic_bots.bot.Client", return_value=client):
                    bot.run()
                self.assertEqual(bot.doing, "не пускают")
                self.assertEqual(bot.shared["rejected"], {bot.login})
                self.assertEqual(bot.shared["ours"], {"teammate": "other"})
                self.assertIsNone(bot.client)
                self.assertIsNone(bot.room_id)
                client.connect.assert_called_once()
                client.close.assert_called_once()

    def test_graceful_departure_keeps_only_other_bots_in_shared_roster(self):
        bot = self.bot()
        client = self.client()
        client.pump.side_effect = lambda _: bot.halt.set()
        bot.shared["ours"] = {"teammate": "other"}
        with patch("magic_bots.bot.Client", return_value=client):
            bot.run()
        self.assertEqual(bot.shared["ours"], {"teammate": "other"})
        self.assertEqual(bot.doing, "не в игре")
        self.assertIsNone(bot.client)
        client.close.assert_called_once()

    def test_successful_explicit_retry_clears_previous_rejection(self):
        bot = self.bot()
        bot.shared["rejected"] = {bot.login, "another"}
        client = self.client()
        client.pump.side_effect = lambda _: bot.halt.set()
        with patch("magic_bots.bot.Client", return_value=client):
            bot.run()
        self.assertEqual(bot.shared["rejected"], {"another"})
        self.assertEqual(bot.doing, "не в игре")

    def test_disconnect_clears_room_and_group_identity_before_retry(self):
        bot = self.bot()
        client = self.client()
        bot.room_id, bot.room_name = 6, "Previous"
        client.pump.side_effect = ConnectionError("offline")

        def retry(_):
            self.assertIsNone(bot.room_id)
            self.assertEqual(bot.room_name, "")
            self.assertNotIn(bot.login, bot.shared["ours"])
            self.assertIsNone(bot.client)
            bot.halt.set()

        bot._wait_retry = retry
        with patch("magic_bots.bot.Client", return_value=client):
            bot.run()
        client.close.assert_called_once()
