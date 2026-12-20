"""Игровые бои, заклинания, турниры и команды."""

from .model import Command


COMMANDS = {
    # BM и ZM. Удары, расстановка и смена хода подтверждаются тегом.
    "BATTLESTATUS": Command(required=("state",), replies=("BATTLESTATUS",)),
    "CHARABILITY": Command(required=("coords",), optional=("ability_id", "item_id", "slot_id"),
                           one_of=("ability_id", "item_id", "slot_id"), replies=("CHARABILITY",)),
    "CHARPLACE": Command(required=("coords",), replies=("CHARPLACE",)),
    "CHARREADY": Command(),
    "CHARRETREAT": Command(),
    "DELEFFECT": Command(required=("effect_id",)),
    "FIGHTCONFIRMANSWER": Command(required=("answer",)),
    "GETBATTLEINFO": Command(replies=("GETBATTLEINFO",), read_only=True),
    "GETEFFECTS": Command(replies=("SETEFFECTS",), read_only=True),
    "GETFIGHTLIST": Command(replies=("FIGHTLIST",), read_only=True),
    "GETSPELLBOOK": Command(replies=("GETSPELLBOOK",), read_only=True),
    "GETSPELLMODIFIERS": Command(required=("ability_id",), replies=("GETSPELLMODIFIERS",),
                                 read_only=True),
    "GROUPFIGHTCONFIRMANSWER": Command(required=("battle_id", "answer")),
    "OBJKICK": Command(required=("id",)),
    "PLACEFINISH": Command(replies=("PLACEFINISH",)),
    "SHOWCELL": Command(required=("coords",)),
    "SPELLBIND": Command(required=("ability_id", "slot_id"), replies=("SPELLBIND",)),
    "SPELLUNBIND": Command(optional=("ability_id", "slot_id"),
                          one_of=("ability_id", "slot_id"), replies=("SPELLUNBIND",)),
    "SPELLUPGRADE": Command(required=("ability_id", "modifier_id"), optional=("errorHandler",),
                            replies=("SPELLUPGRADE",)),
    "TURNFINISH": Command(replies=("TURNFINISH",)),

    # TOURNEYSTATUS и TEAMINFO приходят без тега как события.
    "GETTOURNEYINFO": Command(required=("tourney_id",), replies=("GETTOURNEYINFO",), read_only=True),
    "GETTOURNEYLIST": Command(replies=("GETTOURNEYLIST",), read_only=True),
    "GETTOURNEYRATE": Command(optional=("uid",), replies=("GETTOURNEYRATE",), read_only=True),
    "GETTOURNEYSTATUS": Command(required=("tourney_id",), read_only=True),
    "JOINTOURNEY": Command(required=("tourney_id",)),
    "LEAVETOURNEY": Command(required=("tourney_id",)),
    "READYTOURNEY": Command(required=("tourney_id",)),
    "CREATETEAM": Command(required=("name", "size"), optional=("logo",)),
    "DISBANDTEAM": Command(required=("size",)),
    "LEAVETEAM": Command(required=("size",)),
    "UPDATETEAM": Command(required=("size",)),
}
