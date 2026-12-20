"""Вход, персонаж, комнаты, диалоги и вложения."""

from .model import Command


def _login_fields(body):
    def supplied(key):
        return isinstance(body.get(key), str) and bool(body[key])

    if not (supplied("login") and supplied("auth") or supplied("rsid") or supplied("tk")):
        raise ValueError("нужны логин и пароль, сессия или токен")


COMMANDS = {
    "HELLO": Command(optional=("caller",), replies=("HELLO",), read_only=True),
    "LOGIN": Command(
        optional=("login", "auth", "errorHandler", "foo", "rid", "cache", "rsid", "tk"),
        replies=("LOGIN", "RSIDFAIL"),
        check=_login_fields,
    ),
    "PONG": Command(optional=("time",)),
    "CHARLIST": Command(optional=("errorHandler",), replies=("CHARLIST",), read_only=True),
    "CHARSELECT": Command(required=("id",), optional=("errorHandler",), replies=("CHARSELECT",)),
    "CHARCREATE": Command(
        required=("name", "race", "class", "gender"),
        optional=("misc", "errorHandler"),
        replies=("CHARCREATE",),
    ),
    "CHARDELETE": Command(required=("id",), optional=("errorHandler",), replies=("CHARDELETE",)),
    "CHARSAVE": Command(replies=("CHARSAVE",)),
    "CHARNOOB": Command(required=("noobset",)),
    "CUSTOMIZE": Command(
        optional=("misc", "name", "race", "class", "gender"),
        one_of=("misc", "name", "race", "class", "gender"),
        replies=("CUSTOMIZE",),
    ),
    "GETCHARINFO": Command(
        optional=("id", "short", "nonoob"), replies=("GETCHARINFO",), read_only=True,
    ),
    "GETCHARSETTINGS": Command(replies=("GETCHARSETTINGS",), read_only=True),
    "SETCHARSETTINGS": Command(
        optional=("cellGrid", "ambientSoundsPlay", "mobsSoundPlay", "mastVol", "tickTime",
                  "qualityF", "show_tutorial", "chatFontSize", "loadSounds", "showMoveZone",
                  "oldSVolume", "show_auras", "allow_aim", "allow_tooltip", "show_animation",
                  "animation_speed", "signed", "mute", "hpbar", "item_chat", "breath", "TrConf"),
        replies=("SETCHARSETTINGS",),
    ),
    "GETROOM": Command(replies=("GETROOM",), read_only=True),
    "GETROOMOBJECTS": Command(replies=("GETROOMOBJECTS",), read_only=True),
    "GETWORLDMAP": Command(optional=("world_id",), replies=("GETWORLDMAP",), read_only=True),
    "OPENMAP": Command(optional=("uid",)),
    "GETOBJINFO": Command(required=("id",), replies=("GETOBJINFO",), read_only=True),
    "CHARMOVE": Command(required=("start", "finish", "path"), replies=("CHARMOVE",)),
    "CHARSTOP": Command(required=("finish",), replies=("CHARSTOP",)),
    "CHARPOSITION": Command(replies=("CHARPOSITION",), read_only=True),
    "CHARREST": Command(replies=("CHARREST",)),
    "CHARSTAND": Command(replies=("CHARSTAND",)),
    # Успешное действие может вместо квитанции открыть диалог или сменить комнату.
    "INTERACT": Command(required=("id",), optional=("action", "color")),
    "DIALOGANSWER": Command(required=("answer_id",), optional=("dialog_id",)),
    # Отчёт с сетевым журналом сохраняется без ответного BUGREPORT.
    "BUGREPORT": Command(required=("report",), optional=("log",), raw_data="optional"),
    "SOUNDGET": Command(required=("uid",), replies=("SOUNDGET",), read_only=True),
    "SOUNDSET": Command(
        optional=("text",), replies=("SOUNDSET",), raw_data="required", raw_limit=250000,
    ),
}
