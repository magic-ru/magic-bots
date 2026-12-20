"""Выборочная проверка команд чтения на тестовом игровом аккаунте."""

import argparse
import json
from pathlib import Path
from time import monotonic

from magic_bots import accounts, settings
from magic_bots.client import Client, ServerError
from magic_bots.protocol import COMMANDS


READS = (
    "GETROOM", "GETROOMOBJECTS", "GETCHARINFO", "CHARPOSITION", "GETGROUPINFO",
    "GETSPELLBOOK", "INVENTORY", "INVENTORY_USABLE", "STATSGET",
    "GETCHARSETTINGS", "QUESTLIST", "GETTOURNEYLIST",
)


class ReadClient(Client):
    def send(self, kind, params=None, *, raw_data=None):
        if kind in READS or kind in ("HELLO", "LOGIN", "CHARLIST", "CHARSELECT", "PONG", "GETBATTLEINFO"):
            return super().send(kind, params, raw_data=raw_data)


def report(**record):
    print(json.dumps(record, ensure_ascii=False), flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-account", type=int, default=1, help="номер тестового аккаунта в списке")
    parser.add_argument("--request", choices=READS, action="append")
    args = parser.parse_args(argv)
    config = json.loads(Path("config.json").read_text(encoding="utf-8"))
    game = {**settings.DEFAULTS["game"], **(config.get("game") or {})}
    path = config.get("accounts") or accounts.ACCOUNTS_FILE
    skipped = set(config.get("skip") or ())
    test_accounts = [
        pair for pair in accounts.load(path)
        if pair[0] not in skipped and pair[0].lower().startswith(("test", "mwb", "bot"))
    ]
    if not 1 <= args.test_account <= len(test_accounts):
        report(stage="login", ok=False, error="no configured test account")
        return 2

    client = ReadClient(*test_accounts[args.test_account - 1], host=game["host"], port=game["port"],
                        char_index=int(game["char"] or 0))
    client.team_fights = False
    failures = 0
    group_events = []

    def remember_group(kind):
        def remember(data):
            tag = data.get("tag")
            group_events.append({
                "kind": kind, "has_tag": "tag" in data,
                "zero_tag": tag in (0, "0"), "empty_tag": tag in (None, ""),
            })
        return remember

    for kind in ("GROUPINFO", "LEAVEGROUP"):
        client.on(kind, remember_group(kind))
    try:
        client.connect()
        report(stage="login", ok=True, test_account=args.test_account)
        for kind in args.request or READS:
            assert COMMANDS[kind].read_only and COMMANDS[kind].replies
            params = {"id": client.wire_uid} if kind == "GETCHARINFO" else {}
            started = monotonic()
            group_events.clear()
            try:
                reply, data = client.request_player(kind, params, timeout=3.0)
            except TimeoutError:
                failures += 1
                report(request=kind, ok=False, error="timeout",
                       **({"group_events": group_events} if kind == "GETGROUPINFO" else {}))
            except ServerError as error:
                failures += 1
                report(request=kind, ok=False, error=error.kind)
            else:
                result = data.get("result")
                report(request=kind, reply=reply, ok=True, elapsed_ms=round((monotonic() - started) * 1000),
                       tagged="tag" in data, result=result if type(result) is int else None)
    except (OSError, ServerError) as error:
        report(stage="session", ok=False, error=type(error).__name__)
        return 2
    finally:
        client.close()
        report(stage="close", ok=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
