"""Ходьба по мирной локации: дойти, тронуть, уйти в соседнюю комнату.

Дорогу между локациями подсказывает карта (magic_bots/atlas.py): куда ведёт
переход, сервер не говорит, а go_to по ней доводит до нужной комнаты откуда
угодно - переход за переходом.

Вне боя ходят и наискосок, а путь персонаж отшагивает с анимацией: сервер
отвечает сразу, а координаты меняются постепенно. Поэтому после хода ждём
прибытия и докладываем CHARSTOP - пока персонаж считается идущим, он ничего не
может, и ни разговор с торговцем, ни переход в другую локацию не срабатывают.

Всё здесь работает с ботом (magic_bots/bot.py): ему принадлежат клиент, карта комнаты и
паузы, которые прерывает начавшийся бой. Прогулка и данж берут отсюда одно и то
же - разница только в том, куда идти.
"""
import random

from magic_bots import atlas
from magic_bots.client import ServerError
from magic_bots.world import PASSABLE, distance

NEAR_ENOUGH = 2       # с такого расстояния сервер принимает INTERACT
TOO_FAR = 161         # ответ INTERACT: стоим слишком далеко


def _same_room(bot, room):
    return (room is not None and str(bot.room_id) == str(room)
            and getattr(getattr(bot, "client", None), "room_pending", False) is not True)


def _can_travel(bot, room):
    return (bot.client is not None and _same_room(bot, room) and not bot.stopping()
            and not (bot.client.fight or bot.client.my_turn or bot.waiting))


def walk_to(bot, target, stop_next_to=True):
    """Дойти до клетки. Возвращает, вышло ли."""
    client = bot.client
    room = bot.room_id
    if not _can_travel(bot, room):
        return False
    me = client.my_cell()
    if me is None:
        return False
    gap = 1 if stop_next_to else 0
    if distance(me, target, straight=False) <= gap:
        return True

    bot.field.blocked = client.busy_cells()
    path, finish = bot.field.walk(me, target, stop_next_to=stop_next_to)
    if not path:
        return False
    client.stand()
    position = client.pos_n
    client.move(me, finish, path)
    try:
        moved = client.wait("CHARMOVE", 2.0)
    except (TimeoutError, ServerError):
        return False
    # CHARMOVE сообщает конец пути, реальная клетка закрепится после CHARSTOP.
    if _same_room(bot, room) and client.pos_n == position:
        client.cell = me
    if moved.get("result") not in (None, 140, "140") or not _can_travel(bot, room):
        return False
    finish = client.cell_of(moved.get("finish"))
    if finish is None:
        return False
    path = moved.get("path", path)
    if not isinstance(path, str) or not bot.rest(min(1.5 + len(path) * 0.55, 14.0)):
        return False
    if not _can_travel(bot, room):
        return False
    previous = client.cell
    client.stop(finish)
    client.cell = previous
    try:
        stopped = client.wait("CHARSTOP", 2.0)
    except (TimeoutError, ServerError):
        if _can_travel(bot, room):
            client.send("CHARPOSITION", {})
        return False
    if stopped.get("result") not in (None, 150, "150") or not _can_travel(bot, room):
        return False
    client.cell = finish
    return (bot.linger("move") and _can_travel(bot, room)
            and distance(finish, target, straight=False) <= gap)


def touch(bot, oid):
    """Тронуть объект: разговор, переход, нападение - всё через это.

    Возвращает 0 при подтверждении, код отказа от сервера или None без ответа.
    Ответа ждём, пока он не придёт: полтора «на всякий случай» - это полторы
    секунды простоя там, где сервер отвечает за десятые доли.
    """
    client = bot.client
    room = bot.room_id
    if not _can_travel(bot, room):
        return None
    client.stand()                         # сидя ни поговорить, ни ударить
    if not bot.linger("touch") or not _can_travel(bot, room):
        return None
    mark = client.interact_n
    dialog_open = False
    placement = client.place_left

    def entered_dialog(data):
        nonlocal dialog_open
        dialog_open = dialog_open or data.get("opp_id") == oid

    def accepted():
        return (dialog_open or client.fight or (client.place_left and client.place_left != placement)
                or (bot.room_id is not None and str(bot.room_id) != str(room)))

    client.on("DIALOGSTART", entered_dialog)
    try:
        client.send("INTERACT", {"id": oid})
        client.until(lambda: client.interact_n != mark or accepted(), 2.0)
        if client.interact_n != mark:
            return client.interact
        return 0 if accepted() else None
    finally:
        client.handlers["DIALOGSTART"].remove(entered_dialog)


def take_exit(bot, door=None):
    """Уйти в соседнюю локацию через переход. Без указания - через любой."""
    doors = bot.client.things("exit")
    if not doors:
        return False
    oid, _, cell = door or random.choice(doors)
    return use_exit(bot, oid, cell)


def use_exit(bot, oid, cell, what="в другую локацию"):
    """Пройти названным переходом.

    Подходим вплотную, стоим как перед дверью, потом трогаем. Бывает, что от
    нажатия рядом сервер не переносит - тогда встаём прямо на клетку перехода.
    """
    was = bot.room_id

    def changed_room():
        return _same_room(bot, bot.room_id) and str(bot.room_id) != str(was)

    bot.doing = "иду к переходу"
    bot.say("иду к переходу на %s" % (cell,))
    if not walk_to(bot, cell, stop_next_to=True):
        return False

    bot.say("перехожу %s" % what)
    answer = touch(bot, oid)
    # ждём не время, а саму смену комнаты: перенос обычно приходит сразу, но
    # срок берём с запасом - на нём мы ничего не теряем
    bot.until(changed_room, 6.0)
    if (not changed_room() and answer in (0, TOO_FAR) and _can_travel(bot, was)
            and walk_to(bot, cell, stop_next_to=False)):
        # встанем прямо на клетку: от соседней сервер иногда не переносит
        if not changed_room() and _can_travel(bot, was):
            touch(bot, oid)
            bot.until(changed_room, 5.0)
    if not changed_room():
        bot.say("переход не сработал, останусь пока здесь")
        return False
    return True


def step_aside(bot, low=2, high=6):
    """Отойти от двери.

    Сервер ставит вошедшего на саму клетку перехода, и там боты стоят столбиком,
    загораживая проход друг другу. Отходят только те, кто в этой комнате
    остаётся: в проходной топтаться незачем, всё равно идём дальше.
    """
    near = free_cells_near(bot, low, high)
    if not near:
        return False
    return walk_to(bot, random.choice(near), stop_next_to=False)


def door_cell(bot, oid, fallback=None):
    """Где стоит объект: сперва смотрим комнату, потом карту.

    Скрытых объектов - вроде входа в подземелье - сервер в комнате не присылает,
    но INTERACT по ним работает, если стоять рядом. Тогда и нужна карта.
    """
    for known, _, cell in bot.client.things():
        if known == oid:
            return cell
    return tuple(fallback) if fallback else None


def go_to(bot, room_id, chart=None, limit=12):
    """Дойти до комнаты из любой другой: переход за переходом по карте.

    Возвращает, добрались ли. False значит «не сейчас»: началась драка, дорога
    неизвестна или переход не сработал - занятие попробует позже.
    """
    if room_id is None or not _same_room(bot, bot.room_id):
        return False
    if _same_room(bot, room_id):
        return True
    chart = chart or atlas.load()
    if not chart:
        bot.say("карты нет, дорогу не подскажу: сними её - main.py atlas")
        return False
    for _ in range(limit):
        if _same_room(bot, room_id):
            return True
        if bot.stopping() or not _same_room(bot, bot.room_id):
            return False
        path = chart.route(bot.room_id, room_id)
        if path is None:
            bot.say("из «%s» дороги в «%s» не знаю"
                    % (chart.name(bot.room_id) if bot.room_id else "?", chart.name(room_id)))
            return False
        step = path[0]
        cell = door_cell(bot, step["id"], step.get("at"))
        if not cell:
            bot.say("перехода %s в комнате не видно" % step["id"])
            return False
        bot.doing = "иду в «%s»" % chart.name(room_id)
        if not use_exit(bot, step["id"], cell, "в «%s»" % chart.name(step["to"])):
            return False
    return _same_room(bot, room_id)


def free_cells_near(bot, low=3, high=8):
    """Свободные клетки поблизости - куда можно просто прогуляться."""
    me = bot.client.my_cell()
    if not me or not bot.field.property:
        return []
    busy = bot.client.busy_cells()
    return [cell for cell, value in bot.field.property.items()
            if value >= PASSABLE and cell not in busy and low <= distance(me, cell) <= high]


def nearest_mob(bot, skip=()):
    """Ближайший моб или None. Данжу этого хватает, чтобы найти себе дело.

    skip - кого не предлагать: в комнате попадаются мобы, которых сервер трогать
    не даёт, вроде чужого призванного духа.
    """
    me = bot.client.my_cell()
    mobs = [row for row in bot.client.things("mob") if row[0] not in skip]
    if not me or not mobs:
        return None
    return min(mobs, key=lambda row: distance(me, row[2], straight=False))


def attack(bot, oid, cell):
    """Напасть самому: подойти и тронуть - от этого и начинается бой.

    Возвращает ответ сервера: 0 - принято, 161 - далеко, 162 - трогать нельзя,
    None - не дошли. Ответ важен: по нему видно, что цель не годится, и её не
    стоит бить снова и снова.
    """
    if not walk_to(bot, cell, stop_next_to=True):
        return None
    answer = touch(bot, oid)
    # от удачного касания начинается бой, и ждать дольше нечего
    bot.until(lambda: bot.client.fight or bot.client.situation != "normal", 2.0)
    return answer
