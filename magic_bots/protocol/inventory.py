"""Инвентарь, экипировка и улучшение предметов."""

from .model import Command


COMMANDS = {
    "INVENTORY": Command(replies=("INVENTORY",), read_only=True),
    "INVENTORY_USABLE": Command(replies=("INVENTORY_USABLE",), read_only=True),
    "GETITEMINFO": Command(required=("item_id",), replies=("GETITEMINFO",), read_only=True),
    "ITEMDRESS": Command(required=("item_id", "slot"), replies=("ITEMDRESS",)),
    "ITEMUNDRESS": Command(required=("item_id",), optional=("slot",), replies=("ITEMUNDRESS",)),
    "ITEMBIND": Command(required=("item_id", "slot_id"), replies=("ITEMBIND",)),
    "ITEMUNBIND": Command(required=("item_id",), replies=("ITEMUNBIND",)),
    "ITEMUSE": Command(required=("item_id",), optional=("room_id",), replies=("ITEMUSE",)),
    # При частичном удалении стопки сервер присылает только INVENTORY_ITEM_ADD.
    "ITEMDESTROY": Command(required=("item_id",), optional=("count",)),
    "ITEMUPGRADEPREVIEW": Command(
        required=("item_id",), replies=("ITEMUPGRADEPREVIEW",), read_only=True,
    ),
    "ITEMENCHANTUPGRADEPREVIEW": Command(
        required=("item_id",), replies=("ITEMUPGRADEPREVIEW",), read_only=True,
    ),
    "ITEMUPGRADE": Command(required=("item_id", "component_id", "count"), replies=("ITEMUPGRADE",)),
    "ITEMUPGRADEMONEY": Command(required=("item_id",), replies=("ITEMUPGRADEMONEY",)),
    "SHOWHELMET": Command(required=("visible",)),
}
