"""Один переход на соседнюю свободную клетку и обратно в той же комнате."""

import argparse
import json
from collections import deque
from pathlib import Path
from time import monotonic
from unittest.mock import patch

from magic_bots import accounts, settings, travel
from magic_bots.bot import Bot
from magic_bots.client import Client, ServerError
from magic_bots.human import Human
from magic_bots.world import neighbours


class MovementClient(Client):
    allowed = {
        "HELLO", "LOGIN", "CHARLIST", "CHARSELECT", "PONG", "GETROOM", "GETCHARINFO",
        "GETBATTLEINFO", "CHARPOSITION", "CHARSTAND", "CHARMOVE", "CHARSTOP",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.endpoints = set()
        self.moves = []
        self.sent = []
        self.received = deque(maxlen=12)
        self.team_fights = False

    def send(self, kind, params=None, *, raw_data=None):
        if kind in ("CHARMOVE", "CHARSTOP") and self.cell_of((params or {}).get("finish")) not in self.endpoints:
            raise RuntimeError("движение выходит за границы проверяемого маршрута")
        if kind in self.allowed:
            self.sent.append(kind)
            return super().send(kind, params, raw_data=raw_data)

    def absorb(self, kind, data):
        self.received.append(kind)
        if kind in ("CHARMOVE", "CHARSTOP", "CHARPOSITION"):
            result = data.get("result")
            self.moves.append({"packet": kind, "result": result if type(result) is int else None})
        super().absorb(kind, data)


def report(**record):
    print(json.dumps(record, ensure_ascii=False), flush=True)


def check_reconnect(bot):
    sessions = []
    ready = []
    enter = bot.enter
    started = monotonic()

    def create(*args, **kwargs):
        client = MovementClient(*args, **kwargs)
        sessions.append(client)
        return client

    def observe_enter():
        enter()
        if bot.client is not None and bot.room_id is not None and not bot.client.room_pending:
            ready.append({"room": bot.room_name, "position": bot.client.my_cell(),
                          "elapsed_ms": round((monotonic() - started) * 1000)})
            report(stage="entered", session=len(sessions), **ready[-1])
            if len(ready) == 2:
                bot.halt.set()

    with patch("magic_bots.bot.Client", side_effect=create), patch.object(bot, "enter", observe_enter):
        bot.run(minutes=0.25)
    restored = len(ready) == 2 and ready[-1]["position"] is not None
    closed = all(client.conn is None or client.conn.sock.fileno() < 0 for client in sessions)
    report(stage="reconnect", ok=restored and closed, sessions=len(sessions), entered=len(ready),
           sockets_closed=closed, elapsed_ms=round((monotonic() - started) * 1000))
    return int(not (restored and closed))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--restore", nargs=2, type=int, metavar=("X", "Y"))
    mode.add_argument("--idle", action="store_true", help="проверить восемь секунд без движения")
    mode.add_argument("--reconnect", action="store_true", help="проверить повторный вход после обрыва")
    parser.add_argument("--room", help="ожидаемая комната при возврате на исходную клетку")
    parser.add_argument("--test-account", type=int, help="номер тестового аккаунта в списке")
    args = parser.parse_args(argv)
    if args.restore and not args.room:
        parser.error("--restore требует --room")

    config = json.loads(Path("config.json").read_text(encoding="utf-8"))
    game = {**settings.DEFAULTS["game"], **(config.get("game") or {})}
    path = config.get("accounts") or accounts.ACCOUNTS_FILE
    skipped = set(config.get("skip") or ())
    tests = [pair for pair in accounts.load(path) if pair[0] not in skipped
             and pair[0].lower().startswith(("test", "mwb", "bot"))]
    index = len(tests) if args.test_account is None else args.test_account
    if not 1 <= index <= len(tests):
        report(stage="login", ok=False, error="no test account")
        return 2
    login, secret = tests[index - 1]
    bot = Bot(login, secret, [], game=game, human=Human({"on": False, "chat": False}))
    bot.say = lambda _: None
    if args.reconnect:
        return check_reconnect(bot)
    client = MovementClient(login, secret, host=game["host"], port=game["port"],
                            char_index=int(game["char"] or 0))
    bot.client = client
    client.can_act = bot._can_continue
    client.on("GETROOM", bot.on_room)
    stage = "login"
    started = monotonic()

    def position():
        _, packet = client.request_player("CHARPOSITION", timeout=3.0)
        return client.cell_of(packet)

    try:
        client.connect()
        stage = "room"
        if not client.ask_room(4) or client.fight or client.room_pending:
            report(stage="room", ok=False, error="room unavailable or in battle")
            return 2
        if args.idle:
            stage = "idle"
            started = monotonic()
            stable = bot.rest(8.0)
            actual = position() if stable else None
            report(stage=stage, ok=actual is not None, position=actual,
                   elapsed_ms=round((monotonic() - started) * 1000),
                   recent_packets=list(client.received))
            return int(actual is None)
        origin = position()
        occupied = {cell for _, _, cell in client.things()}
        nearby = [cell for _, cell in neighbours(origin) if bot.field.free(cell) and cell not in occupied
                  ] if origin and bot.field.property else []
        if args.restore:
            goal = tuple(args.restore)
            report(stage="restore_position", room=bot.room_name, position=origin, expected=goal)
            if bot.room_name != args.room:
                report(stage="restore", ok=False, error="unexpected room")
                return 1
            if origin == goal:
                report(stage="restore", ok=True, position=origin, already_there=True)
                return 0
            if goal not in nearby:
                report(stage="restore", ok=False, error="target is not a free adjacent cell")
                return 1
        else:
            goal = nearby[0] if nearby else None
        if goal is None:
            report(stage="route", ok=False, error="no free adjacent cell")
            return 2

        room = bot.room_id
        client.endpoints = {origin, goal}
        report(stage="route", ok=True, test_account=index, room=bot.room_name, start=origin, adjacent=goal)
        stage = "restore" if args.restore else "outward"
        client.moves.clear()
        outward = travel.walk_to(bot, goal, stop_next_to=False)
        actual = position()
        report(stage=stage, ok=outward and actual == goal, position=actual, packets=client.moves)
        if args.restore:
            return int(not (outward and actual == goal))
        if bot.room_id != room or client.room_pending or client.fight or actual not in client.endpoints:
            report(stage="return", ok=False, error="changed room, battle or unexpected position")
            return 1
        stage = "return"
        client.moves.clear()
        returned = travel.walk_to(bot, origin, stop_next_to=False)
        actual = position()
        report(stage=stage, ok=returned and actual == origin, position=actual, packets=client.moves)
        return int(not (outward and returned and actual == origin))
    except (OSError, RuntimeError, ServerError) as error:
        report(stage=stage, ok=False, error=type(error).__name__,
               server_closed=str(error) == "сервер закрыл соединение",
               recent_requests=client.sent[-8:], packets=client.moves,
               recent_packets=list(client.received), elapsed_ms=round((monotonic() - started) * 1000))
        return 2
    finally:
        client.close()
        report(stage="close", ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
