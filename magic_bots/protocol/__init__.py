"""Штатные команды и входящие события игрового протокола."""

from . import combat, commerce, inventory, progression, social, world
from .events import EVENTS


FAMILIES = {
    "world": world.COMMANDS,
    "combat": combat.COMMANDS,
    "inventory": inventory.COMMANDS,
    "commerce": commerce.COMMANDS,
    "social": social.COMMANDS,
    "progression": progression.COMMANDS,
}
COMMANDS = {kind: command for family in FAMILIES.values() for kind, command in family.items()}
if len(COMMANDS) != sum(map(len, FAMILIES.values())):
    raise RuntimeError("команда объявлена в нескольких разделах протокола")


def command_for(kind):
    try:
        return COMMANDS[kind]
    except KeyError:
        raise ValueError("неизвестная игровая команда: %s" % kind) from None
