import threading
import unittest
from unittest.mock import Mock, patch

from magic_bots.bot import Bot
from magic_bots.client import ServerError


class Clock:
    def __init__(self):
        self.now = 0

    def monotonic(self):
        return self.now

    time = monotonic

    def sleep(self, seconds):
        self.now += seconds


class ReconnectTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.bot = Bot("sample", "example", [], stop=threading.Event())
        self.bot.say = Mock()
        self.attempts = []
        self.bot.enter = lambda: self.attempts.append(self.clock.now)
        self.bot.halt.wait = self.clock.sleep
        clock_patch = patch("magic_bots.bot.time", self.clock)
        clock_patch.start()
        self.addCleanup(clock_patch.stop)

    def test_short_disconnects_back_off_and_keep_trying(self):
        self.bot.live = Mock(side_effect=[ConnectionError("offline")] * 6 + [None])

        self.bot.run()

        self.assertEqual(self.attempts, [0, 5, 15, 35, 75, 135, 195])

    def test_stable_session_restores_the_initial_delay(self):
        def live(deadline):
            if len(self.attempts) == 2:
                self.clock.sleep(30)
            if len(self.attempts) < 4:
                raise ConnectionError("offline")

        self.bot.live = live
        self.bot.run()

        self.assertEqual(self.attempts, [0, 5, 40, 50])

    def test_connection_timeouts_recover_after_several_failed_attempts(self):
        enter = self.bot.enter

        def timed_entry():
            enter()
            if len(self.attempts) <= 6:
                raise TimeoutError("no reply")

        self.bot.enter = timed_entry
        self.bot.live = Mock()
        self.bot.run()

        self.assertEqual(self.attempts, [0, 5, 15, 35, 75, 135, 195])
        self.bot.live.assert_called_once()

    def test_individual_and_fleet_stop_interrupt_retry_wait(self):
        for event in (self.bot.halt, self.bot.stop):
            with self.subTest(individual=event is self.bot.halt):
                self.clock.now = 0
                self.attempts.clear()
                self.bot.halt.clear()
                self.bot.stop.clear()
                self.bot.live = Mock(side_effect=[ConnectionError("offline"), None])

                def advance_and_stop(seconds):
                    self.clock.now += seconds
                    event.set()

                with patch.object(self.clock, "sleep", advance_and_stop):
                    with patch.object(self.bot.halt, "wait", advance_and_stop):
                        self.bot.run()

                self.assertLessEqual(self.clock.now, 0.25)
                self.assertEqual(self.attempts, [0])

    def test_retry_wait_respects_run_duration(self):
        self.bot.live = Mock(side_effect=ConnectionError("offline"))

        self.bot.run(minutes=1)

        self.assertEqual(self.attempts, [0, 5, 15, 35])
        self.assertEqual(self.clock.now, 60)

    def test_account_rejection_stops_retries_immediately(self):
        self.bot.enter = Mock(side_effect=ServerError("AuthenticationFailed"))

        self.bot.run()

        self.bot.enter.assert_called_once()
        self.assertEqual(self.bot.shared["rejected"], {"sample"})
        self.assertEqual(self.clock.now, 0)

    def test_repeated_protocol_errors_stop_retrying(self):
        self.bot.live = Mock(side_effect=[ServerError("Unexpected")] * 5 + [None])

        self.bot.run()

        self.assertEqual(self.attempts, [0, 5, 15, 35, 75])
