"""Прицеливание: куда бить, чтобы вышло больше толку.

Способность описана двумя фигурами. aim - откуда её можно применить: Circle
разрешает любую клетку в пределах дальности, Cross - только те, что лежат с нами
на одной оси. aoe - что накроет удар: Point бьёт одну клетку, Line прошивает
насквозь, Circle накрывает всё вокруг точки.

Плюс требование direct_sight: между нами и клеткой не должно быть чужих спин.
"""
from magic_bots.world import STEPS, STRAIGHT, distance


def on_axis(me, cell):
    """Клетка лежит с нами на одной оси - для прицела вида Cross."""
    return me[0] == cell[0] or me[1] == cell[1]


def line_cells(me, cell, length):
    """Клетки, которые прошьёт линейный удар от нас в сторону cell."""
    dx = (cell[0] > me[0]) - (cell[0] < me[0])
    dy = (cell[1] > me[1]) - (cell[1] < me[1])
    if not dx and not dy:
        return []
    return [(me[0] + dx * step, me[1] + dy * step) for step in range(1, length + 1)]


def sight_clear(me, cell, busy):
    """Проверить промежуточные клетки с тем же округлением, что на сервере."""
    dx, dy = cell[0] - me[0], cell[1] - me[1]
    if not dx and not dy:
        return True
    if abs(dx) >= abs(dy):
        return all((x, int(me[1] + dy * (x - me[0]) / dx + 0.5)) not in busy
                   for x in range(min(me[0], cell[0]) + 1, max(me[0], cell[0])))
    return all((int(me[0] + dx * (y - me[1]) / dy + 0.5), y) not in busy
               for y in range(min(me[1], cell[1]) + 1, max(me[1], cell[1])))


def covered(ability, me, spot, enemies):
    """Сколько противников накроет удар, если целить в spot."""
    if ability.aoe_class == "Circle":
        return sum(1 for cell in enemies if distance(spot, cell) <= ability.aoe_range)
    if ability.aoe_class == "Line":
        line = set(line_cells(me, spot, max(ability.aoe_range, 1)))
        return sum(1 for cell in enemies if cell in line)
    return sum(1 for cell in enemies if cell == spot)


def aim_points(ability, me, enemies, field):
    """Клетки, по которым имеет смысл ударить, от лучшей к худшей."""
    reach = ability.max_range
    spots = set()
    for cell in enemies:
        spots.add(cell)
        if ability.aoe_class == "Circle":
            # по площади выгоднее бить не в самого врага, а в середину группы
            for code in STRAIGHT:
                dx, dy = STEPS[code]
                spots.add((cell[0] + dx, cell[1] + dy))

    good = []
    for spot in spots:
        gap = distance(me, spot)
        if not ability.min_range <= gap <= reach:
            continue
        if ability.aim_class == "Cross" and not on_axis(me, spot):
            continue
        if field is not None and not field.inside(spot):
            continue
        hits = covered(ability, me, spot, enemies)
        if hits:
            good.append((hits, -gap, spot))
    good.sort(reverse=True)
    return [spot for _, _, spot in good]
