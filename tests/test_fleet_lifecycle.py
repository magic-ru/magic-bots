import threading
import unittest
from unittest.mock import Mock, patch

from magic_bots.bot import Bot
from magic_bots.fleet import START_PAUSE, Fleet
from magic_bots.human import Human


class StubBot:
    def __init__(self, login):
        self.login = self.name = login
        self.stop = threading.Event()
        self.halt = threading.Event()
        self.closed = threading.Event()

    def run(self, minutes):
        self.stop.wait()

    def forget(self):
        pass

    def close(self):
        self.closed.set()


class FleetLifecycleTest(unittest.TestCase):
    def fleet(self, *plans):
        fleet = Fleet({"start_pause": 0.001, "humanize": {"on": False}})
        fleet.build = Mock(side_effect=plans)
        self.addCleanup(fleet.stop, timeout=1)
        return fleet

    def test_manually_started_bot_is_skipped_by_the_launcher(self):
        first, second = StubBot("first"), StubBot("second")
        fleet = self.fleet([(first, 0), (second, 0)])
        paused = threading.Event()
        proceed = threading.Event()

        def pause(*args):
            paused.set()
            proceed.wait(2)
            return 0

        with patch.object(Human, "pause", side_effect=pause):
            self.assertTrue(fleet.start())
            try:
                self.assertTrue(paused.wait(2))
                self.assertTrue(fleet.wake_bot(second.login)[0])
                self.assertFalse(second.closed.is_set())
            finally:
                proceed.set()
                fleet.launcher.join(2)

        self.assertFalse(fleet.launcher.is_alive())
        self.assertEqual([thread.name for thread in fleet.threads], ["first", "second"])

    def test_stop_only_closes_bots_from_the_run_it_stopped(self):
        first, second = StubBot("sample"), StubBot("sample")
        fleet = self.fleet([(first, 0)], [(second, 0)])
        self.assertTrue(fleet.start())
        launcher = fleet.launcher
        launcher.join(2)
        waiting = threading.Event()
        proceed = threading.Event()

        def delayed_join(timeout=None):
            waiting.set()
            proceed.wait(2)

        with patch.object(launcher, "join", side_effect=delayed_join):
            stopper = threading.Thread(target=fleet.stop, args=(0,), daemon=True)
            stopper.start()
            try:
                self.assertTrue(waiting.wait(2))
                fleet.crew[first.login].join(2)
                self.assertTrue(fleet.start())
            finally:
                proceed.set()
                stopper.join(2)

        self.assertFalse(stopper.is_alive())
        self.assertTrue(first.closed.is_set())
        self.assertFalse(second.closed.is_set())
        self.assertFalse(second.stop.is_set())

    def test_background_stop_signals_before_waiting_for_threads(self):
        bot = StubBot("sample")
        fleet = self.fleet([(bot, 0)])
        self.assertTrue(fleet.start())
        launcher = fleet.launcher
        launcher.join(2)
        waiting = threading.Event()
        proceed = threading.Event()

        def delayed_join(timeout=None):
            waiting.set()
            proceed.wait(2)

        with patch.object(launcher, "join", side_effect=delayed_join):
            try:
                self.assertTrue(fleet.stop(timeout=0, background=True))
                self.assertTrue(waiting.wait(2))
                self.assertTrue(bot.stop.is_set())
                self.assertFalse(bot.closed.is_set())
                self.assertFalse(fleet.stop(timeout=0, background=True))
            finally:
                proceed.set()
            self.assertTrue(bot.closed.wait(2))

    def test_halt_before_the_bot_loop_prevents_entering_the_game(self):
        bot = Bot("sample", "example", [])
        bot.say = Mock()
        bot.enter = Mock(side_effect=bot.halt.set)
        run = bot.run
        waiting = threading.Event()
        proceed = threading.Event()

        def delayed_run(minutes):
            waiting.set()
            proceed.wait(2)
            run(minutes)

        bot.run = delayed_run
        fleet = self.fleet([(bot, 0)])
        self.assertTrue(fleet.start())
        try:
            self.assertTrue(waiting.wait(2))
            self.assertTrue(fleet.halt_bot(bot.login)[0])
        finally:
            proceed.set()
        thread = fleet.crew[bot.login]
        thread.join(2)

        self.assertFalse(thread.is_alive())
        bot.enter.assert_not_called()

    def test_manually_starting_a_bot_after_global_stop_is_rejected(self):
        bot = StubBot("sample")
        fleet = self.fleet([(bot, 0)])
        self.assertTrue(fleet.start())
        fleet.launcher.join(2)
        self.assertTrue(fleet.stop(timeout=1))

        self.assertFalse(fleet.wake_bot(bot.login)[0])
        self.assertEqual(len(fleet.threads), 1)

    def test_launcher_handles_zero_default_and_maximum_pause(self):
        for value, jitter, expected in (
            (0, 0, 0),
            ("", 0, START_PAUSE),
            (threading.TIMEOUT_MAX, 1, threading.TIMEOUT_MAX),
        ):
            with self.subTest(value=value):
                bot = StubBot("sample")
                fleet = Fleet({"start_pause": value, "humanize": {"on": False}})
                fleet.plan = [(bot, 0)]
                self.addCleanup(fleet.stop)
                self.addCleanup(bot.stop.set)

                with (patch.object(fleet.stop_event, "wait", return_value=False) as wait,
                      patch.object(Human, "pause", return_value=jitter)):
                    fleet.launch(fleet.config)

                wait.assert_called_once_with(expected)

    def test_running_launcher_keeps_the_pause_from_its_start(self):
        bot = StubBot("sample")
        fleet = self.fleet([(bot, 0)])
        entered = threading.Event()
        proceed = threading.Event()
        ready = threading.Event()
        delays = []
        launch = fleet.launch

        def delayed_launch(*args):
            entered.set()
            if proceed.wait(2):
                launch(*args)

        def record_delay(delay=None):
            if delay is None:
                return ready.wait(2)
            delays.append(delay)
            return False

        with patch.object(fleet, "launch", side_effect=delayed_launch):
            self.assertTrue(fleet.start())
            try:
                self.assertTrue(entered.wait(2))
                fleet.config = {**fleet.config, "start_pause": 40}
                with patch.object(fleet.stop_event, "wait", side_effect=record_delay):
                    proceed.set()
                    fleet.launcher.join(2)
            finally:
                proceed.set()
                ready.set()

        self.assertFalse(fleet.launcher.is_alive())
        self.assertEqual(delays, [0.001])
