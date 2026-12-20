"""Квесты, характеристики, перки, ранги и достижения."""

from .model import Command


COMMANDS = {
    "ACHIVEMENTS": Command(optional=("id",), replies=("ACHIVEMENTS",), read_only=True),
    "ACHIVEMENTSET": Command(required=("rank_id", "is_active"), replies=("ACHIVEMENTSET",)),
    "GETRANK": Command(required=("rank",), optional=("id",), replies=("GETRANK",), read_only=True),
    "PERKBUY": Command(required=("perk_id",), replies=("PERKBUY",)),
    "PERKLIST": Command(replies=("PERKLIST",), read_only=True),
    "PERKRATIO": Command(optional=("ratio",), replies=("PERKRATIO",)),
    "QUESTDECLINE": Command(required=("quest_id",), replies=("QUESTDECLINE",)),
    "QUESTGET": Command(required=("quest_id",), replies=("QUESTGET",), read_only=True),
    "QUESTLIST": Command(replies=("QUESTLIST",), read_only=True),
    "QUESTREWARDSUBMIT": Command(required=("quest_id",), optional=("alter",)),
    "STATSCHANGE": Command(required=("stat_points",), replies=("STATSCHANGE",)),
    "STATSGET": Command(replies=("STATSSET",), read_only=True),
}
