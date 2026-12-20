"""Снимок группы для настроенных тестовых персонажей."""

import argparse
import json
import sys
from collections import Counter, deque
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

from magic_bots import accounts, settings
from magic_bots.activities.dungeon import Dungeon
from magic_bots.activities.party import Party
from magic_bots.client import Client, ServerError


READ = {
    "HELLO", "LOGIN", "CHARLIST", "CHARSELECT", "GETROOM", "GETCHARINFO",
    "CHARPOSITION", "GETGROUPINFO", "GETBATTLEINFO", "GETSPELLBOOK", "PONG",
}
GROUP = {"INVITEGROUP", "JOINCONFIRMANSWER", "LEAVEGROUP"}


class SessionClosed(ConnectionError):
    def __init__(self, label):
        self.label = label


class RecruitmentCheck(Dungeon):
    def enter(self, bot, chart, plan):
        raise ValueError("проверка заканчивается у входа в подземелье")


class TestClient(Client):
    def __init__(self, label, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.label = label
        self.incoming = Counter()
        self.outgoing = Counter()
        self.team_fights = False
        self.group_sent = False
        self.group_targets = set()
        self.group_schema = None
        self.map_room = {}
        self.version = None
        self.recent = deque(maxlen=8)
        self.requests = deque(maxlen=8)
        self.invite_result = None
        self.leave_confirmations = 0
        self.character_id_format = None

    def send(self, kind, params=None):
        if kind not in READ and not (self.group_sent and kind in GROUP):
            return
        if kind in ("INVITEGROUP", "JOINCONFIRMANSWER") and (params or {}).get("id") not in self.group_targets:
            raise ValueError("участник приглашения не входит в тестовый набор")
        if kind == "LEAVEGROUP" and params:
            raise ValueError("тестовый аккаунт может вывести из группы только себя")
        self.outgoing[kind] += 1
        if kind == "CHARSELECT":
            value = str((params or {}).get("id") or "")
            self.character_id_format = (
                "person-<digits>" if value.removeprefix("person-").isdecimal()
                and value.startswith("person-") else ("digits" if value.isdecimal() else "other")
            )
        sent = super().send(kind, params)
        self.requests.append((kind, self.conn.tag))
        return sent

    def absorb(self, kind, data):
        self.incoming[kind] += 1
        tag = str(data.get("tag") or "")
        self.recent.append((kind, int(tag) if tag.isdecimal() and len(tag) < 8 else None))
        if kind == "HELLO":
            self.version = str(data.get("version"))[:30]
        if kind == "GETROOM":
            room = data.get("room")
            self.map_room = room if isinstance(room, dict) else data
        if kind == "INVITEGROUP":
            self.invite_result = data.get("result")
        if kind == "LEAVEGROUP" and data.get("result") in (None, 0, "0"):
            self.leave_confirmations += 1
        if kind == "GROUPINFO":
            members = data.get("members") or []
            self.group_schema = {
                "leader_type": type(data.get("leader")).__name__,
                "members_type": type(members).__name__,
                "member_fields": sorted(members[0]) if isinstance(members, list)
                and members and isinstance(members[0], dict) else [],
            }
        super().absorb(kind, data)


def report(stage, **fields):
    print(json.dumps({"stage": stage, **fields}, ensure_ascii=False), flush=True)


def drain(clients, seconds, until=None, *, closed=None):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        if closed is not None and all(client in closed for client in clients):
            return False
        for client in clients:
            if closed is not None and client in closed:
                continue
            try:
                client.pump(0)
            except ConnectionError as exc:
                if closed is None:
                    raise SessionClosed(client.label) from exc
                closed.add(client)
        if until and until():
            return True
    return False


def exact_group(leader, clients, expected):
    return all(
        (set(one.in_group()) == expected and one.group.get("leader") == leader.uid)
        if one.uid in expected else not one.in_group()
        for one in clients
    )


def invite(dungeon, bot, plan, guest, clients, expected):
    leader = bot.client
    leader.group_sent = True
    before = leader.outgoing["INVITEGROUP"]
    try:
        dungeon.gather(bot, None, plan)
        candidate_matches = dungeon.pending_invite == guest.uid
        received = candidate_matches and drain(
            clients, 6, lambda: guest.invited and guest.invited["uid"] == leader.uid
        )
        if received:
            dungeon.gather(bot, None, plan)
    except SessionClosed:
        raise
    except ConnectionError as exc:
        raise SessionClosed(leader.label) from exc
    single_invite = leader.outgoing["INVITEGROUP"] == before + 1
    if not (received and single_invite):
        report("invite", guest=guest.label, received=received,
               expected_candidate=candidate_matches, single_invite=single_invite)
        return False
    report("invite pending", guest=guest.label, leader_members=len(leader.in_group()),
           invite_result=leader.invite_result, held_on_next_gather=single_invite)
    guest.group_sent = True
    guest.answer_invite(leader.uid)
    acknowledged = drain(clients, 6, lambda: exact_group(leader, clients, expected))
    report("invite", guest=guest.label, received=True, group_updated=acknowledged,
           members=[len(one.in_group()) for one in clients], exact_test_accounts=acknowledged)
    return acknowledged


def clean_up(clients):
    closed = set()
    drain(clients, 0.6, closed=closed)
    test_ids = {one.uid for one in clients}
    confirmed = True
    for one in reversed(clients):
        if one in closed or not (one.group_sent and one.in_group()
                                 and set(one.in_group()).issubset(test_ids)):
            continue
        before = one.leave_confirmations

        def left():
            return one.leave_confirmations > before and not any(
                one.uid in other.in_group() for other in clients
                if other is not one and other not in closed
            )

        try:
            one.leave_group()
            confirmed = drain(clients, 4, left, closed=closed) and confirmed
        except OSError:
            closed.add(one)
            confirmed = False
            report("cleanup error", label=one.label)
        report("cleanup", label=one.label, leave_reply=one.leave_confirmations > before,
               still_listed_in_other_sessions=any(
                   one.uid in other.in_group() for other in clients
                   if other is not one and other not in closed))
    return confirmed and not any(one.in_group() for one in clients if one not in closed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--accounts", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--invite", action="store_true",
                        help="собрать группу только из выбранных тестовых персонажей")
    options = parser.parse_args(argv)
    if options.invite and options.accounts < 2:
        parser.error("--invite требует --accounts 2 или 3")
    cfg = json.loads(Path("config.json").read_text(encoding="utf-8"))
    game = {**settings.DEFAULTS["game"], **(cfg.get("game") or {})}
    source = cfg.get("accounts") or accounts.ACCOUNTS_FILE
    test_accounts = [(name, secret) for name, secret in accounts.load(source)
                     if name.lower().startswith(("test", "mwb", "bot"))
                     and name not in (cfg.get("skip") or ())]
    clients = []
    stage = "connect"
    result = 0

    try:
        if len(test_accounts) < options.accounts:
            report("failed", phase=stage, kind="not enough configured test accounts")
            return 2
        for idx, pair in enumerate(test_accounts[:options.accounts], 1):
            client = TestClient(str(idx), *pair, host=game["host"], port=game["port"],
                                char_index=int(game["char"] or 0))
            clients.append(client)
            client.connect()
            stage = "initial state"
            client.ask_room(seconds=3)
            client.refresh_self()
            client.ask_group()
            client.send("GETBATTLEINFO", {})
            stage = "connect"
        drain(clients, 2)
        selected = {client.uid for client in clients}
        distinct = len(selected) == len(clients) and None not in selected
        report("initial", distinct_characters=distinct, characters=[{
            "label": client.label, "version": client.version,
            "room": str(client.map_room.get("name") or client.map_room.get("room_id") or "")[:100],
            "level": client.stats.get("level"), "group_members": len(client.in_group()),
            "group_replies": client.incoming["GROUPINFO"],
            "empty_group_replies": client.incoming["LEAVEGROUP"],
            "group_in_character_info": bool(client.char.get("group")),
            "numeric_id": bool(client.uid and client.uid.isdecimal()),
            "character_id_format": client.character_id_format,
            "battle": bool(client.fight or client.battle),
        } for client in clients])
        if not options.invite:
            return result

        same_room = len({client.map_room.get("room_id") for client in clients}) == 1
        same_room = same_room and bool(clients and clients[0].map_room.get("room_id"))
        canonical_ids = distinct and all(uid.isdecimal() for uid in selected)
        safe_to_group = canonical_ids and same_room and not any(
            client.in_group() or client.char.get("group") or client.fight or client.battle or client.invited
            for client in clients
        )
        if not safe_to_group:
            report("group scenario", executed=False, same_room=same_room, canonical_ids=canonical_ids)
            return 1

        leader, *guests = clients
        room_id = leader.map_room["room_id"]
        dungeon = RecruitmentCheck({"size": len(clients), "levels": []})
        dungeon.settled = room_id
        party = Party()
        bot = SimpleNamespace(client=leader, login=leader.label, room_id=room_id, say=lambda _: None,
                              linger=lambda _: None,
                              shared={"party": party, "ours": {one.label: one.uid for one in clients}})
        plan = {"from": room_id}
        world = str(dungeon.options["world"])
        targets = {"person-" + uid for uid in selected}
        for one in clients:
            one.group_targets = targets - {"person-" + one.uid}
        for guest in guests:
            party.wait(guest.label, guest.uid, world)

        stage = "pre-invite state"
        info_before, pos_before = leader.info_n, leader.pos_n
        leader.refresh_self()
        received = drain(clients, 3, lambda: leader.info_n > info_before and leader.pos_n > pos_before)
        report(stage, current_character_replied=received)
        if not received:
            return 1
        expected = {leader.uid}
        for guest in guests:
            stage = "invite " + guest.label
            expected.add(guest.uid)
            if not invite(dungeon, bot, plan, guest, clients, expected):
                return 1
        stage = "group state"
        before = [one.incoming["GROUPINFO"] for one in clients]
        for one in clients:
            one.ask_group()
        queried = drain(clients, 5, lambda: all(
            one.incoming["GROUPINFO"] > count for one, count in zip(clients, before)))
        exact = exact_group(leader, clients, selected)
        report(stage,
               members=[len(one.in_group()) for one in clients],
               exact_test_accounts=exact,
               leader_confirmed=leader.leads_group(),
               query_replies=[one.incoming["GROUPINFO"] > count
                              for one, count in zip(clients, before)],
               schema=leader.group_schema)
        result = 0 if queried and exact else 1
    except (OSError, ServerError, ValueError, AttributeError) as exc:
        report("failed", phase=stage, kind=type(exc).__name__,
               server_code=exc.kind[:80] if isinstance(exc, ServerError) else None,
               session=exc.label if isinstance(exc, SessionClosed) else None,
               recent_events={one.label: list(one.recent) for one in clients},
               recent_requests={one.label: list(one.requests) for one in clients})
        result = 2
    finally:
        opened = [one for one in clients if one.conn is not None]
        try:
            if any(one.group_sent for one in opened) and not clean_up(opened):
                result = 2
                report("cleanup incomplete")
        finally:
            for one in opened:
                one.close()
            report("closed", sessions=len(opened))
    return result


if __name__ == "__main__":
    sys.exit(main())
