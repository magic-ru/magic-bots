"""Карта боя: клетки, расстояния, поиск пути.

Поле изометрическое, ходить можно по восьми направлениям. Сервер принимает путь
строкой цифр, где каждая цифра - шаг:

    0 (-1,-1)   1 (0,-1)   2 (1,-1)   3 (1,0)
    4 (1,1)     5 (0,1)    6 (-1,1)   7 (-1,0)

Таблица взята из CharDObject.directionToCoords - именно так клиент разворачивает
присланный сервером путь обратно в координаты.

Ходьба в бою и ходьба в мире различаются, и путать их нельзя:

    в бою                             в мире
    только вдоль осей: шаг            можно и наискосок
    наискосок считается за два
    расстояние dx+dy                  расстояние max(dx, dy)
    шагов не больше очков хода (mp)    сколько угодно
    после хода спросить CHARPOSITION   дождаться анимации и послать CHARSTOP

Поэтому у Field два входа: route - для боя, walk - для мира. Оба зовут path,
но подставляют своё, и на месте вызова видно, о какой ходьбе речь.

Сам путь ищем так же, как PathFinder живого клиента: волна от себя, а дорога
собирается обратно от цели. Кратчайших путей обычно много, и выбор между ними -
это и есть походка: клиент забирает наискосок сразу, а прямой отрезок оставляет
напоследок. Пойди бот иначе - те же клетки, а видно, что не человек.
"""
from collections import deque
from functools import lru_cache

STEPS = {
    0: (-1, -1), 1: (0, -1), 2: (1, -1), 3: (1, 0),
    4: (1, 1), 5: (0, 1), 6: (-1, 1), 7: (-1, 0),
}

# в бою наискосок не ходят: такой шаг считается за два, и сервер его не примет.
# Значит остаются только прямые направления
STRAIGHT = (1, 3, 5, 7)


def distance(a, b, straight=True):
    """Сколько шагов между клетками.

    В бою ходят только вдоль осей, поэтому считаем по-манхэттенски: наискосок
    выйдет два шага, а не один.
    """
    dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
    return dx + dy if straight else max(dx, dy)


def neighbours(cell, straight=True):
    x, y = cell
    codes = STRAIGHT if straight else STEPS
    for code in codes:
        dx, dy = STEPS[code]
        yield code, (x + dx, y + dy)


# Порядок, в котором живой клиент разбирает соседей, собирая путь обратно от цели
# (PathFinder.pathFinder): сперва по горизонтали, потом по вертикали, и только
# после - диагонали. Из-за обратного хода это значит, что в готовом пути диагонали
# оказываются в начале, а прямой отрезок - в конце: персонаж сперва забирает
# наискосок, а дальше идёт прямо. Повторяем этот порядок дословно - иначе бот
# ходит теми же клетками, но не так, как человек
BACK_ORDER = ((-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (1, 1), (-1, 1), (1, -1))
BACK_STRAIGHT = BACK_ORDER[:4]     # в бою диагоналей нет

CODES = {step: code for code, step in STEPS.items()}

ROW = 37  # ширина поля, зашита в Room.createRoom
# клетки, где нет объектов и куда пускает карта: свойство больше единицы,
# так же решает PathFinder живого клиента
PASSABLE = 2


def unpack_map(text):
    """Карта приходит строкой вида "0:202;2;1;0:34" - значение и сколько раз.

    Клетки уложены змейкой: чётные ряды слева направо, нечётные - обратно.
    Возвращает {(x, y): свойство}.
    """
    cells = {}
    if not isinstance(text, str):
        return cells
    index = 0
    for chunk in text.split(";"):
        if not chunk:
            break
        value, _, count = chunk.partition(":")
        try:
            value = int(value)
            count = int(count) if count else 1
        except ValueError:
            break
        if count <= 0:
            break
        for _ in range(count):
            y, rest = divmod(index, ROW)
            x = ROW - rest - 1 if y % 2 else rest
            cells[(x, y)] = value
            index += 1
    return cells


@lru_cache(maxsize=32)
def _room_map(text):
    cells = unpack_map(text)
    width = max((x for x, _ in cells), default=-1) + 1
    height = max((y for _, y in cells), default=-1) + 1
    return cells, width, height


class Field:
    """Занятость клеток. Обо всём остальном знает бой."""

    def __init__(self, width=0, height=0):
        self.width = width
        self.height = height
        self.blocked = set()
        self.property = {}

    @classmethod
    def from_room(cls, room):
        field = cls()
        terrain = room.get("map")
        cells, field.width, field.height = _room_map(terrain if isinstance(terrain, str) else "")
        field.property = cells.copy()
        return field

    def inside(self, cell):
        x, y = cell
        # shortcut: без снимка берём штатную сетку 37×37, при иных размерах нужна карта
        return 0 <= x < (self.width or ROW) and 0 <= y < (self.height or ROW)

    def free(self, cell):
        if not self.inside(cell) or cell in self.blocked:
            return False
        if self.property and self.property.get(cell, 0) < PASSABLE:
            return False
        return True

    def route(self, start, goal, limit=None, stop_next_to=False):
        """Путь для боя: только вдоль осей, шагов не больше limit - очков хода."""
        return self.path(start, goal, limit=limit, stop_next_to=stop_next_to, straight=True)

    def walk(self, start, goal, stop_next_to=False):
        """Путь для мира: можно наискосок, очки хода на шаги не тратятся."""
        return self.path(start, goal, stop_next_to=stop_next_to, straight=False)

    def path(self, start, goal, limit=None, stop_next_to=False, straight=True):
        """Кратчайший путь от start. Возвращает (строка направлений, конечная клетка).

        Считаем как живой клиент: сперва волной размечаем, за сколько шагов
        доходим до каждой клетки, а потом собираем дорогу обратно от цели,
        перебирая соседей в порядке BACK_ORDER. Порядок и решает, каким из равных
        по длине путей пойдёт персонаж.

        limit - сколько шагов по силам, лишнее обрезаем и идём насколько дойдём.
        stop_next_to - встать вплотную к цели, а не на неё саму.
        straight - только вдоль осей: так ходят в бою. Вне боя можно и наискосок.
        """
        if start == goal and not stop_next_to:
            return "", start
        if not self.inside(start) or not self.inside(goal):
            return None, start
        if not stop_next_to and not self.free(goal):
            return None, start
        wave = {start: 0}
        queue = deque([start])
        reached = None
        while queue:
            cell = queue.popleft()
            if self._is_goal(cell, goal, stop_next_to, straight):
                reached = cell
                break
            for _, step in neighbours(cell, straight=straight):
                if step in wave or not self.free(step):
                    continue
                wave[step] = wave[cell] + 1
                queue.append(step)
        if reached is None:
            return None, start

        route = []
        cell = reached
        while cell != start:
            prev = self._back(cell, wave, straight)
            if prev is None:
                return None, start      # такого не бывает, но лучше без пути
            route.append(CODES[(cell[0] - prev[0], cell[1] - prev[1])])
            cell = prev
        route.reverse()
        if limit is not None and len(route) > limit:
            route = route[:max(0, limit)]
        cell = start
        for code in route:
            dx, dy = STEPS[code]
            cell = (cell[0] + dx, cell[1] + dy)
        return "".join(str(c) for c in route), cell

    @staticmethod
    def _back(cell, wave, straight):
        """Откуда пришли в эту клетку: первый сосед, до которого ближе."""
        here = wave[cell]
        for dx, dy in (BACK_STRAIGHT if straight else BACK_ORDER):
            step = (cell[0] + dx, cell[1] + dy)
            if step in wave and wave[step] < here:
                return step
        return None

    @staticmethod
    def _is_goal(cell, goal, stop_next_to, straight):
        if stop_next_to:
            return distance(cell, goal, straight) == 1
        return cell == goal
