"""Группы, список игроков, кланы, чат и почта."""

import re

from .model import Command


def _check_chat(body, expected=None):
    message = body["text"]
    if not isinstance(message, str) or not message.strip():
        raise ValueError("нужен текст сообщения")
    if re.match(r"/\w+", message.lstrip()):
        raise ValueError("нужен текст без команды чата")
    channel = body.get("channel")
    if channel is not None and channel not in ("regular", "private", "group", "clan", "trade"):
        raise ValueError("неизвестный игровой канал")
    if expected is not None and channel is not None and channel != expected:
        raise ValueError("канал не совпадает с типом сообщения")
    if channel == "private" and not body.get("target"):
        raise ValueError("нужен получатель личного сообщения")


def _letter_id(value):
    return (type(value) is int and value > 0
            or isinstance(value, str) and value.isdecimal() and bool(value.lstrip("0")))


def _check_postbox(body):
    operation = body["cmd"]
    if operation == "send":
        if not (isinstance(body.get("login"), str) and body["login"].strip()
                and isinstance(body.get("header"), str) and isinstance(body.get("body"), str)):
            raise ValueError("для письма нужны получатель, заголовок и текст")
        if "item_id" in body:
            raise ValueError("item_id относится к уже полученному письму")
    elif operation in ("open", "take", "delete"):
        target = body.get("item_id")
        if operation != "open" and isinstance(target, (list, tuple)):
            valid = bool(target) and all(_letter_id(item) for item in target)
        else:
            valid = _letter_id(target)
        if not valid:
            raise ValueError("нужен идентификатор письма")
        if set(body) - {"cmd", "item_id"}:
            raise ValueError("поля отправки относятся к новому письму")
    else:
        raise ValueError("неизвестное действие с письмом")


def _chat(channel=None):
    private = channel == "private"
    return Command(required=("text", "target") if private else ("text",),
                   optional=("channel",) if private else ("channel", "target"),
                   check=lambda body: _check_chat(body, channel))

COMMANDS = {
    "GETGROUPINFO": Command(replies=("GROUPINFO", "LEAVEGROUP"), read_only=True,
                            untagged=("GROUPINFO", "LEAVEGROUP")),
    "INVITEGROUP": Command(required=("id",), replies=("INVITEGROUP",)),
    "JOINCONFIRMANSWER": Command(required=("id", "answer"), replies=("JOINCONFIRMANSWER",)),
    "LEADERGROUP": Command(required=("id",)),
    "LEAVEGROUP": Command(optional=("id",)),
    "FRIENDLIST": Command(optional=("filter",), replies=("FRIENDLIST",), read_only=True),
    "SEARCHPERSON": Command(required=("name_mask",), optional=("exact",),
                            replies=("SEARCHPERSON",), read_only=True),
    "ADDFRIEND": Command(optional=("id", "name"), one_of=("id", "name"), replies=("ADDFRIEND",)),
    "REMOVEFRIEND": Command(required=("id",), replies=("REMOVEFRIEND",)),
    "ADDFOE": Command(optional=("id", "name"), one_of=("id", "name"), replies=("ADDFOE",)),
    "REMOVEFOE": Command(required=("id",), replies=("REMOVEFOE",)),
    "CLANINVITE": Command(required=("id",), replies=("CLANINVITE",)),
    "CLANCONFIRMANSWER": Command(required=("id", "answer")),
    "CLANOUT": Command(required=("id",), replies=("CLANOUT",)),
    "CLANLEAVE": Command(),
    "CHATLIST": Command(replies=("CHATLIST",), read_only=True),
    "CHATMESSAGE": _chat(),
    "CHATMESSAGEREGULAR": _chat("regular"),
    "CHATMESSAGEPRIVATE": _chat("private"),
    "CHATMESSAGEGROUP": _chat("group"),
    "CHATMESSAGECLAN": _chat("clan"),
    "CHATMESSAGETRADE": _chat("trade"),
    "ITEMCHATMESSAGE": Command(required=("text",), optional=("target",), check=_check_chat),
    "POSTBOX_LIST": Command(optional=("short", "forward"), replies=("POSTBOX_LIST",), read_only=True),
    # У операций нет общего ответа: открытие возвращает счётчик, пустое письмо может промолчать.
    "POSTBOX_PROCESS": Command(required=("cmd",), optional=("item_id", "login", "header", "body",
                                                          "money", "items", "style"),
                               check=_check_postbox),
    "ITEMTOGIFT": Command(replies=("ITEMTOGIFT",), read_only=True),
    "GIFTLIST": Command(replies=("GIFTLIST",), read_only=True),
    "ITEMGIFT": Command(required=("item_id", "target_id"), optional=("message",)),
    "ITEMTOCAST": Command(replies=("ITEMTOCAST",), read_only=True),
    "ITEMCAST": Command(required=("item_id", "target_id")),
}
