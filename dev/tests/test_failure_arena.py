import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from magic_bots.activities.arena import ArenaSignup, CONFIRM_WAIT
from magic_bots.activities.squad import Squad
from magic_bots.client import Client


def arena_row(tourney_id="7", **fields):
    row = {
        "tourney_id": tourney_id, "status": "ADMITTING", "can_join": 1,
        "min_level": 5, "max_level": 6, "claims": 0, "req_claims": 4,
        "fee": {"money": 2},
    }
    return {**row, **fields}


class ArenaFailureTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.squad = Squad()
        for api in ("time", "monotonic"):
            clock = patch("magic_bots.activities.arena.time." + api, lambda: self.now)
            clock.start()
            self.addCleanup(clock.stop)
        self.activity, self.bot = self.make_bot("first")

    def make_bot(self, login, *, level=5, role="Mage", char=None, **options):
        client = Client("test", "test", host="127.0.0.1", port=1)
        client.stats = {"level": level}
        client.char = {"class": role, "money": 20, **(char or {})}
        client.conn = Mock()
        client.until = Mock()
        bot = SimpleNamespace(
            login=login, shared={"squad": self.squad}, client=client,
            claim=None, summoned=None, waiting=None, doing="в мире",
            say=Mock(), pump=Mock(), underground=False,
            _can_continue=Mock(return_value=True),
        )
        activity = ArenaSignup(options)
        activity.start(bot)
        return activity, bot

    def emit(self, kind, data, bot=None):
        (bot or self.bot).client.absorb(kind, data)

    def listed(self, *rows, bot=None):
        self.emit("GETTOURNEYLIST", {"list": list(rows)}, bot)

    def status(self, status, tourney_id="7", **fields):
        self.emit("TOURNEYSTATUS", {"tourney_id": tourney_id, "status": status, **fields})

    def sent(self, kind, bot=None):
        return [args[1] for args, _ in (bot or self.bot).client.conn.send.call_args_list if args[0] == kind]

    def test_terminal_status_releases_own_claim(self):
        for tourney_id, finish in enumerate(("CANCEL", "CANCELLED", "WIN", "LOSE", "FINISHED"), 7):
            with self.subTest(finish=finish):
                self.status("ADMITTING", str(tourney_id))
                self.status(finish, str(tourney_id))
                self.assertIsNone(self.activity.joined)
                self.assertIsNone(self.bot.claim)
                self.assertIsNone(self.bot.summoned)
                self.assertIsNone(self.bot.waiting)
                self.assertEqual(self.squad.size(), 0)
        self.assertEqual(self.sent("READYTOURNEY"), [])

    def test_terminal_status_without_local_claim_does_not_restore_it(self):
        self.status("CANCEL")
        self.status("CANCEL")
        self.assertIsNone(self.activity.joined)
        self.assertEqual(self.squad.size(), 0)

    def test_local_cancel_does_not_close_arena_for_other_bots(self):
        other, bot = self.make_bot("second")
        self.listed(arena_row())
        self.listed(arena_row(), bot=bot)
        self.status("ADMITTING")
        self.status("CANCEL")
        self.assertEqual(other.pick()["tourney_id"], "7")

    def test_terminal_status_for_another_arena_keeps_own_claim(self):
        self.status("ADMITTING")
        self.status("CANCEL", "8")
        self.assertEqual(self.activity.joined, "7")
        self.assertEqual(self.squad.size(), 1)

    def test_only_waiting_status_requests_readiness(self):
        for status in ("ADMITTING", "PAUSED", "ACTIVE", "READY", "BATTLE", "RUNNING"):
            with self.subTest(status=status):
                self.status(status)
                self.assertEqual(self.sent("READYTOURNEY"), [])
                self.assertEqual(self.activity.joined, "7")
        self.status("WAITING")
        self.assertEqual(self.sent("READYTOURNEY"), [{"tourney_id": "7"}])

    def test_duplicate_waiting_does_not_repeat_readiness(self):
        self.status("WAITING", tour=1)
        self.status("WAITING", tour=1)
        self.assertEqual(self.sent("READYTOURNEY"), [{"tourney_id": "7"}])

    def test_waiting_callback_cannot_send_readiness_after_stop(self):
        self.bot._can_continue.return_value = False
        self.status("WAITING")
        self.assertEqual(self.sent("READYTOURNEY"), [])

    def test_new_waiting_round_can_request_readiness(self):
        self.status("WAITING", tour=1)
        self.status("WAITING", tour=2)
        self.assertEqual(len(self.sent("READYTOURNEY")), 2)

    def test_ready_can_return_to_waiting(self):
        self.status("WAITING")
        self.status("READY")
        self.status("WAITING")
        self.assertEqual(len(self.sent("READYTOURNEY")), 2)

    def test_unknown_status_does_not_confirm_a_claim(self):
        self.status("UNKNOWN")
        self.status(None)
        self.assertIsNone(self.activity.joined)
        self.assertIsNone(self.activity.confirmed)
        self.assertEqual(self.sent("READYTOURNEY"), [])

    def test_join_rejection_clears_the_reservation_during_the_send_wait(self):
        self.listed(arena_row())
        self.bot.client.until.side_effect = lambda done, timeout: (
            self.emit("JOINTOURNEYERROR", {"result": 7}), done()
        )[1]
        self.assertFalse(self.activity.join(self.bot))
        self.assertEqual(self.squad.size(), 0)
        self.assertIsNone(self.bot.claim)

    def test_unrelated_or_delayed_rejection_keeps_confirmed_claim(self):
        self.status("ADMITTING")
        self.emit("JOINTOURNEYERROR", {"result": 7})
        self.assertEqual(self.activity.joined, "7")
        self.assertEqual(self.squad.size(), 1)

    def test_tagged_protocol_error_releases_its_join_reservation(self):
        self.listed(arena_row())
        self.bot.client.conn.send.return_value = {"tag": 8}
        self.activity.join(self.bot)
        self.emit("ERROR", {"tag": "8", "error": "NotExists"})
        self.assertIsNone(self.activity.joined)
        self.assertEqual(self.squad.size(), 0)

    def test_other_protocol_error_cannot_release_join_reservation(self):
        self.listed(arena_row())
        self.bot.client.conn.send.return_value = {"tag": 8}
        self.activity.join(self.bot)
        self.emit("ERROR", {"tag": "9", "error": "NotExists"})
        self.emit("ERROR", {"error": "NotExists"})
        self.assertEqual(self.activity.joined, "7")
        self.assertEqual(self.squad.size(), 1)

    def test_join_cannot_send_after_stop_during_reservation(self):
        self.listed(arena_row())
        self.bot.say.side_effect = lambda _: setattr(self.bot._can_continue, "return_value", False)
        self.assertFalse(self.activity.join(self.bot))
        self.assertEqual(self.sent("JOINTOURNEY"), [])
        self.assertEqual(self.squad.size(), 0)

    def test_confirm_wait_does_not_mark_an_unconfirmed_join_as_active(self):
        self.listed(arena_row())
        self.assertTrue(self.activity.join(self.bot))
        self.assertIsNone(self.bot.claim)
        self.status("ADMITTING")
        self.assertEqual(self.bot.claim, "арена 7")
        self.assertEqual(self.activity.confirmed, "7")

    def test_fast_ready_event_is_not_overwritten_after_join_wait(self):
        self.listed(arena_row())
        self.bot.client.until.side_effect = lambda done, timeout: (
            self.status("WAITING"), done()
        )[1]
        self.assertTrue(self.activity.join(self.bot))
        self.assertEqual(self.bot.doing, "жду переноса на арену")
        self.assertTrue(self.bot.waiting)

    def test_silence_keeps_one_join_until_server_confirms_absence(self):
        self.listed(arena_row())
        self.activity.join(self.bot)
        self.now += CONFIRM_WAIT
        self.activity.step(self.bot)
        self.assertEqual(self.activity.joined, "7")
        self.assertEqual(self.sent("GETCHARINFO"), [{}])
        self.now += 20
        self.activity.step(self.bot)
        self.activity.step(self.bot)
        self.assertEqual(self.sent("JOINTOURNEY"), [{"tourney_id": "7"}])
        self.emit("GETCHARINFO", {"char": {"tourney": None}})
        self.assertIsNone(self.activity.joined)
        self.assertEqual(self.squad.size(), 0)

    def test_overdue_join_is_confirmed_by_matching_character_info(self):
        self.listed(arena_row())
        self.activity.join(self.bot)
        self.now += CONFIRM_WAIT
        self.activity.step(self.bot)
        self.emit("GETCHARINFO", {"char": {"tourney": {"tourney_id": 7}}})
        self.now += 10
        self.activity.step(self.bot)
        self.assertEqual(self.activity.joined, "7")
        self.assertEqual(self.activity.confirmed, "7")
        self.assertEqual(self.bot.claim, "арена 7")
        self.assertEqual(self.sent("JOINTOURNEY"), [{"tourney_id": "7"}])

    def test_older_character_response_does_not_release_pending_join(self):
        self.listed(arena_row())
        self.activity.join(self.bot)
        self.bot.client.conn.send.return_value = {"tag": "101"}
        self.now += CONFIRM_WAIT
        self.activity.step(self.bot)
        self.emit("GETCHARINFO", {"tag": "100", "char": {"tourney": None}})
        self.assertEqual(self.activity.joined, "7")
        self.emit("GETCHARINFO", {"tag": 101, "char": {"tourney": None}})
        self.assertIsNone(self.activity.joined)

    def test_capacity_update_cannot_cancel_an_unconfirmed_join(self):
        self.listed(arena_row())
        self.activity.join(self.bot)
        self.listed(arena_row(claims=4))
        self.activity.step(self.bot)
        self.assertEqual(self.activity.joined, "7")
        self.assertEqual(self.sent("LEAVETOURNEY"), [])

    def test_transfer_silence_unfreezes_the_bot_after_status_probe(self):
        self.status("WAITING", timeout=12)
        self.now += 12
        self.activity.step(self.bot)
        self.assertEqual(self.sent("GETTOURNEYSTATUS"), [{"tourney_id": "7"}])
        self.now += 5
        self.activity.step(self.bot)
        self.assertIsNone(self.bot.waiting)
        self.assertEqual(self.activity.joined, "7")
        self.assertIsNone(self.bot.claim)

    def test_world_battle_end_checks_claim_without_marking_it_finished(self):
        self.status("READY")
        self.emit("ENDFIGHT", {"state": "win"})
        self.assertEqual(self.activity.joined, "7")
        self.assertEqual(self.sent("GETTOURNEYSTATUS"), [{"tourney_id": "7"}])

    def test_foreign_status_does_not_resolve_postbattle_probe(self):
        self.status("ADMITTING")
        self.emit("ENDFIGHT", {"state": "win"})
        self.now += 4
        self.status("ADMITTING", "8")
        self.now += 1
        self.activity.step(self.bot)
        self.assertEqual(self.sent("GETCHARINFO"), [{}, {}])
        self.assertEqual(self.activity.joined, "7")

    def test_matching_status_resolves_postbattle_probe(self):
        self.status("ADMITTING")
        self.emit("ENDFIGHT", {"state": "win"})
        self.now += 4
        self.status("ADMITTING")
        self.now += 10
        self.activity.step(self.bot)
        self.assertEqual(self.activity.joined, "7")

    def test_next_round_keeps_claim_and_clears_transfer_wait(self):
        self.status("BATTLE")
        self.emit("ENDFIGHT", {"state": "win", "tourneystatus": "nexttour"})
        self.assertEqual(self.activity.joined, "7")
        self.assertIsNone(self.bot.waiting)
        self.assertEqual(self.sent("GETTOURNEYSTATUS"), [{"tourney_id": "7"}])

    def test_final_battle_always_releases_tournament_claim(self):
        for result in ("wintourney", "losetourney"):
            with self.subTest(result=result):
                self.status("ADMITTING")
                self.emit("ENDFIGHT", {"state": "win", "tourneystatus": result})
                self.assertIsNone(self.activity.joined)
                self.assertEqual(self.squad.size(), 0)

    def test_reconnect_resumes_server_claim_before_attempting_another_join(self):
        activity, bot = self.make_bot("returning", char={"tourney": {"tourney_id": 41}})
        self.assertEqual(activity.joined, "41")
        self.assertEqual(bot.claim, "арена 41")
        self.assertEqual(self.sent("GETTOURNEYSTATUS", bot), [{"tourney_id": "41"}])
        self.assertEqual(self.sent("JOINTOURNEY", bot), [])

    def test_empty_snapshot_removes_disappeared_arena(self):
        self.listed(arena_row())
        self.assertIsNotNone(self.activity.pick())
        self.listed()
        self.assertIsNone(self.activity.pick())

    def test_partial_status_cannot_restore_an_arena_to_the_registration_list(self):
        self.listed(arena_row())
        self.listed()
        self.status("ADMITTING")
        self.assertIsNone(self.activity.pick())

    def test_non_admitting_arena_ignores_stale_can_join(self):
        self.listed(arena_row(status="RUNNING", can_join=1))
        self.assertIsNone(self.activity.pick())

    def test_admitting_arena_rejects_explicit_ineligibility(self):
        self.listed(arena_row(can_join="0"))
        self.assertIsNone(self.activity.pick())

    def test_personal_eligibility_does_not_leak_between_squad_members(self):
        other, bot = self.make_bot("second")
        self.listed(arena_row(can_join=1))
        self.listed(arena_row(can_join=0), bot=bot)
        self.assertEqual(self.activity.pick()["tourney_id"], "7")
        self.assertIsNone(other.pick())

    def test_out_of_scope_empty_snapshot_preserves_visible_lobbies(self):
        _, bot = self.make_bot("higher", level=18)
        self.listed(arena_row())
        self.listed(bot=bot)
        self.assertEqual(self.activity.pick()["tourney_id"], "7")

    def test_each_level_scope_can_refresh_its_own_list(self):
        other, bot = self.make_bot("higher", level=18)
        self.bot.client.conn.send.reset_mock()
        bot.client.conn.send.reset_mock()
        self.activity.step(self.bot)
        other.step(bot)
        self.assertEqual(self.sent("GETTOURNEYLIST"), [{}])
        self.assertEqual(self.sent("GETTOURNEYLIST", bot), [{}])

    def test_watcher_in_an_instance_yields_to_an_available_teammate(self):
        other, bot = self.make_bot("second")
        self.activity.step(self.bot)
        self.bot.client.room = {"instance": 1}
        self.activity.step(self.bot)
        bot.client.conn.send.reset_mock()
        other.step(bot)
        self.assertEqual(self.sent("GETTOURNEYLIST", bot), [{}])

    def test_old_watchers_late_snapshot_does_not_restore_stale_arena(self):
        other, bot = self.make_bot("second")
        self.activity.step(self.bot)
        self.listed(arena_row())
        self.now += 4
        other.step(bot)
        self.listed(bot=bot)
        self.listed(arena_row())
        self.assertIsNone(self.activity.pick())

    def test_stale_list_cannot_reopen_started_arena(self):
        other, bot = self.make_bot("second")
        self.listed(arena_row(), bot=bot)
        self.status("WAITING")
        self.listed(arena_row(), bot=bot)
        self.assertIsNone(other.pick())

    def test_requested_arena_must_match_character_level(self):
        activity, bot = self.make_bot("configured", tourney="7")
        self.listed(arena_row(min_level=9, max_level=10), bot=bot)
        self.assertIsNone(activity.pick())

    def test_equal_level_range_prefers_fewer_missing_claims(self):
        self.listed(arena_row("7", req_claims=4, claims=0),
                    arena_row("8", req_claims=8, claims=7))
        self.assertEqual(self.activity.pick()["tourney_id"], "8")

    def test_incomplete_listing_packet_does_not_delete_a_valid_snapshot(self):
        self.listed(arena_row())
        self.emit("GETTOURNEYLIST", {"list": "unavailable"})
        self.assertEqual(self.activity.pick()["tourney_id"], "7")

    def test_incomplete_level_data_skips_only_the_bad_lobby(self):
        self.listed(arena_row(min_level="unknown"), arena_row("8"))
        self.assertEqual(self.activity.pick()["tourney_id"], "8")

    def test_lobby_with_unreadable_fee_does_not_reserve_or_charge(self):
        self.listed(arena_row(fee={"money": "unavailable"}))
        self.assertFalse(self.activity.join(self.bot))
        self.assertEqual(self.squad.size(), 0)
        self.assertEqual(self.sent("JOINTOURNEY"), [])

    def test_every_bot_waits_for_its_own_eligibility_before_sending_join(self):
        other, bot = self.make_bot("second")
        self.listed(arena_row())
        self.assertFalse(other.join(bot))
        self.assertEqual(self.sent("JOINTOURNEY", bot), [])

    def test_disconnected_leave_still_clears_the_reservation(self):
        self.status("ADMITTING")
        self.bot.client.conn.send.side_effect = ConnectionError
        with self.assertRaises(ConnectionError):
            self.activity.finish(self.bot)
        self.assertEqual(self.squad.size(), 0)
        self.assertIsNone(self.activity.joined)


class ArenaSquadFailureTests(unittest.TestCase):
    def setUp(self):
        self.squad = Squad()

    def test_duplicate_reservations_consume_one_slot(self):
        self.squad.update(arena_row())
        self.assertTrue(self.squad.may_join("bot", "7")[0])
        self.assertTrue(self.squad.may_join("bot", "7")[0])
        self.assertEqual(self.squad.size("7"), 1)

    def test_reservation_rechecks_status_after_lobby_changes(self):
        self.squad.update(arena_row())
        self.squad.update({"tourney_id": "7", "status": "RUNNING"})
        self.assertFalse(self.squad.may_join("late", "7")[0])
        self.assertEqual(self.squad.size(), 0)

    def test_only_latest_reservations_yield_when_players_fill_lobby(self):
        self.squad.update(arena_row())
        for login in ("first", "second", "third"):
            self.assertTrue(self.squad.may_join(login, "7")[0])
            self.squad.remember(login, "7")
        self.squad.update(arena_row(claims=6))
        self.assertEqual(self.squad.surplus("7")[0], ["second", "third"])

    def test_pending_reservations_do_not_hide_existing_players(self):
        self.squad.update(arena_row(claims=2))
        self.assertTrue(self.squad.may_join("first", "7")[0])
        self.assertTrue(self.squad.may_join("second", "7")[0])
        self.assertFalse(self.squad.may_join("third", "7")[0])
        self.assertEqual(self.squad.humans("7"), 2)
