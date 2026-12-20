"""Локальный справочник команд игрового клиента."""

import argparse
import json

from magic_bots.protocol import COMMANDS, EVENTS, FAMILIES


def describe(kind):
    command = COMMANDS[kind]
    return {
        "command": kind,
        "required": command.required,
        "optional": command.optional,
        "one_of": command.one_of,
        "replies": command.replies,
        "untagged": command.untagged,
        "read_only": command.read_only,
        "raw_data": command.raw_data,
        "raw_limit": command.raw_limit,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(prog="main.py protocol", description="справочник игрового протокола")
    parser.add_argument("command", nargs="?", choices=sorted(COMMANDS), metavar="КОМАНДА")
    args = parser.parse_args(argv)
    if args.command:
        output = describe(args.command)
    else:
        output = {"commands": {family: sorted(commands) for family, commands in FAMILIES.items()},
                  "events": sorted(EVENTS)}
    print(json.dumps(output, ensure_ascii=False, indent=2))
