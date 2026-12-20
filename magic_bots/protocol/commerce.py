"""Игровые лавки, обмен, склад и аукцион."""

from .model import Command


def _integer(name, value, *, allow_zero=False):
    digits = str(value)
    if not digits.isascii() or not digits.isdecimal() or (not allow_zero and not digits.lstrip("0")):
        raise ValueError(f"{name} должно быть целым числом {'от нуля' if allow_zero else 'больше нуля'}")


def _count(body):
    if "count" in body:
        _integer("count", body["count"])


def _buy_item(body):
    _count(body)
    if "reason" in body and (body["reason"] != "no_money" or str(body["item_id"]) != "4"):
        raise ValueError("reason=no_money применяется к обмену валюты")


def _credit(body):
    if "repay" in body and ("loan" in body or str(body["repay"]) != "1"):
        raise ValueError("для погашения нужен только repay=1")
    if "loan" in body:
        _integer("loan", body["loan"])


def _warehouse_move(body):
    if body["cmd"] not in ("put", "get"):
        raise ValueError("cmd должен быть put или get")
    _integer("item_id", body["item_id"])
    _count(body)


def _exchange_answer(body):
    if body["answer"] not in ("yes", "no", "busy"):
        raise ValueError("answer должен быть yes, no или busy")


def _auction_add(body):
    _integer("buyout", body["buyout"])
    _integer("item_num", body["item_num"])


def _auction_bid(body):
    if str(body["bid"]) not in ("1", "2"):
        raise ValueError("bid должен быть 1 для ставки или 2 для выкупа")


COMMANDS = {
    "GETTRADE": Command(replies=("GETTRADE",), read_only=True, untagged=("GETTRADE",)),
    "ADDBUYITEM": Command(
        required=("item_id",), optional=("count", "reason"), replies=("ADDBUYITEM",), check=_buy_item,
    ),
    "ADDSELLITEM": Command(
        required=("item_id",), optional=("count",), replies=("ADDSELLITEM",), check=_count,
    ),
    "TRADESUBMIT": Command(optional=("reopen",), replies=("TRADESUBMIT",)),
    "TRADECLOSE": Command(replies=("TRADECLOSE",)),
    "REALSHOP": Command(replies=("REALSHOP",), untagged=("REALSHOP",)),
    "CREDIT": Command(optional=("loan", "repay"), replies=("CREDIT",), check=_credit),
    # При успехе сервер обновляет права чата и отправляет сообщение.
    "SILENCE_PAY_REMOVE": Command(),
    "EXCHANGECONFIRMANSWER": Command(
        required=("answer",), replies=("EXCHANGECONFIRMANSWER",), check=_exchange_answer,
    ),
    "EXCHANGEADDITEM": Command(
        required=("item_id",), optional=("count",), replies=("EXCHANGEADDITEM",), check=_count,
    ),
    "EXCHANGEREMOVEITEM": Command(required=("item_id",), replies=("EXCHANGEREMOVEITEM",)),
    "EXCHANGEMONEY": Command(
        required=("money",), replies=("EXCHANGEMONEY",),
        check=lambda body: _integer("money", body["money"], allow_zero=True),
    ),
    "EXCHANGESUBMIT": Command(replies=("EXCHANGESUBMIT", "EXCHANGECOMPLETE"),
                              untagged=("EXCHANGECOMPLETE",)),
    "EXCHANGECANCEL": Command(replies=("EXCHANGECANCEL",)),
    "GETWAREHOUSEINFO": Command(replies=("GETWAREHOUSEINFO",), read_only=True,
                                untagged=("GETWAREHOUSEINFO",)),
    "WAREHOUSE_LIST": Command(replies=("WAREHOUSE_LIST",), read_only=True),
    "WAREHOUSE_PROCESS": Command(
        required=("cmd", "item_id"), optional=("count",), replies=("WAREHOUSE_PROCESS",),
        untagged=("WAREHOUSE_PROCESS",),
        check=_warehouse_move,
    ),
    "WAREHOUSE_RENT": Command(replies=("WAREHOUSE_RENT",), untagged=("WAREHOUSE_RENT",)),
    "WAREHOUSE_CELLS": Command(replies=("WAREHOUSE_CELLS",), untagged=("WAREHOUSE_CELLS",)),
    "AUCTION_LIST": Command(
        optional=(
            "short", "prime_stat", "prime_val", "second_stat", "second_val", "req_class",
            "equipment_type", "item_name", "lvl_min", "lvl_max", "price", "page", "forward",
        ),
        replies=("AUCTION_LIST",),
        read_only=True,
    ),
    "AUCTION_ADD": Command(
        required=("buyout", "item_id", "item_num"), optional=("expire_time",),
        check=_auction_add,
    ),
    # AUCTION_ERROR приходит и при успешной ставке с result=250.
    "AUCTION_BID": Command(
        required=("auction_id", "bid"), optional=("forward",),
        check=_auction_bid,
    ),
}
