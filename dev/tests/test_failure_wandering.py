import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from magic_bots.activities.wandering import Wandering


INTERRUPTIONS = ("fight", "turn", "summons", "stop")


class WanderingScenarios(unittest.TestCase):
    def bot(self):
        return SimpleNamespace(
            client=SimpleNamespace(fight=False, my_turn=False,
                                   things=Mock(return_value=[("npc-1", {"name": "Кузнец"}, (1, 2))])),
            waiting=None, stopping=Mock(return_value=False), doing="",
            say=Mock(), rest=Mock(return_value=True),
        )

    def interrupt(self, bot, reason):
        if reason == "fight":
            bot.client.fight = True
        elif reason == "turn":
            bot.client.my_turn = True
        elif reason == "summons":
            bot.waiting = {"id": "sample"}
        else:
            bot.stopping.return_value = True
        bot.doing = reason

    def test_initial_spread_respects_roaming_preference(self):
        for roam in (False, True):
            for spread, maximum in ((None, 0), (0, 0), (1, 1), (3, 3), ("5", 5), (-1, 0)):
                with self.subTest(roam=roam, spread=spread):
                    activity = Wandering({"roam": roam, "spread": spread})
                    with patch("magic_bots.activities.wandering.random.randint",
                               side_effect=lambda low, high: high) as draw:
                        activity.start(self.bot())
                    self.assertEqual(activity.spread_left, maximum if roam else 0)
                    if maximum and roam:
                        draw.assert_called_once_with(1, maximum)
                    else:
                        draw.assert_not_called()

    def test_urgent_event_prevents_both_new_walks_and_spread(self):
        for reason in INTERRUPTIONS:
            for spread_left in (None, 0, 3):
                with self.subTest(reason=reason, spread_left=spread_left):
                    bot = self.bot()
                    self.interrupt(bot, reason)
                    activity = Wandering()
                    activity.spread_left = spread_left
                    with (patch.object(activity, "chores") as chores,
                          patch("magic_bots.activities.wandering.travel.take_exit") as exit_room):
                        self.assertEqual(activity.step(bot), 0.0)
                    chores.assert_not_called()
                    exit_room.assert_not_called()
                    self.assertEqual(bot.doing, reason)

    def test_npc_wait_stops_on_an_event_during_the_approach_or_interaction(self):
        for reason in INTERRUPTIONS:
            for phase in ("approach", "interact"):
                with self.subTest(reason=reason, phase=phase):
                    bot = self.bot()
                    activity = Wandering()

                    def approach(*args):
                        if phase == "approach":
                            self.interrupt(bot, reason)
                        return True

                    def interact(*args):
                        self.interrupt(bot, reason)
                        return 0

                    with (patch("magic_bots.activities.wandering.travel.walk_to", side_effect=approach),
                          patch("magic_bots.activities.wandering.travel.touch", side_effect=interact) as touch):
                        self.assertFalse(activity.visit_npc(bot))
                    self.assertEqual(touch.call_count, int(phase == "interact"))
                    self.assertEqual(bot.doing, reason)
                    bot.rest.assert_not_called()

    def test_npc_refusal_or_missing_reply_does_not_idle_by_the_npc(self):
        for answer in (None, 161, 162):
            with self.subTest(answer=answer):
                bot = self.bot()
                with (patch("magic_bots.activities.wandering.travel.walk_to", return_value=True),
                      patch("magic_bots.activities.wandering.travel.touch", return_value=answer)):
                    self.assertFalse(Wandering().visit_npc(bot))
                bot.rest.assert_not_called()

    def test_invalid_pause_is_rejected_when_configuring_the_activity(self):
        for pause in (None, [], [1], [1, 2, 3], [0, -1], [0, float("inf")],
                      [float("nan"), 1], ["0", 1], "1,2", [0, 10**400]):
            with self.subTest(pause=pause), self.assertRaises(ValueError):
                Wandering({"pause": pause})

    def test_completed_actions_keep_their_normal_pause(self):
        for span in ([0, 0], [1, 2], [2, 1]):
            for answer in (False, True):
                with self.subTest(span=span, moved=answer):
                    bot = self.bot()
                    activity = Wandering({"pause": span, "spread": 0})
                    activity.start(bot)
                    stroll = Mock(return_value=answer)
                    with (patch.object(activity, "chores", return_value=[stroll]),
                          patch("magic_bots.activities.wandering.random.uniform", return_value=sum(span) / 2)):
                        self.assertEqual(activity.step(bot), sum(span) / 2)
                    stroll.assert_called_once_with(bot)

    def test_interrupted_chore_preserves_urgent_state(self):
        for reason in INTERRUPTIONS:
            with self.subTest(reason=reason):
                bot = self.bot()
                activity = Wandering({"spread": 0})
                activity.start(bot)
                action = Mock(side_effect=lambda bot: self.interrupt(bot, reason))
                with patch.object(activity, "chores", return_value=[action]):
                    self.assertEqual(activity.step(bot), 0.0)
                self.assertEqual(bot.doing, reason)

    def test_initial_transition_success_failure_or_interruption(self):
        for outcome in ("moved", "blocked", "fight", "summons", "stop"):
            with self.subTest(outcome=outcome):
                bot = self.bot()
                activity = Wandering({"spread": 3, "pause": [4, 4]})
                activity.spread_left = 3
                stroll = Mock()

                def take_exit(*args):
                    if outcome in INTERRUPTIONS:
                        self.interrupt(bot, outcome)
                    return outcome == "moved"

                with (patch.object(activity, "chores", return_value=[stroll]),
                      patch("magic_bots.activities.wandering.travel.take_exit", side_effect=take_exit)):
                    wait = activity.step(bot)
                self.assertEqual(wait, {"moved": 3.0, "blocked": 4.0}.get(outcome, 0.0))
                self.assertEqual(activity.spread_left, {"moved": 2, "blocked": 0}.get(outcome, 3))
                self.assertEqual(stroll.call_count, int(outcome == "blocked"))

    def test_walking_waits_for_an_authenticated_session(self):
        for stopping in (False, True):
            with self.subTest(stopping=stopping):
                bot = self.bot()
                bot.client = None
                bot.stopping.return_value = stopping
                self.assertEqual(Wandering().step(bot), 0.0)
