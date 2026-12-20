"""Занятия: чему бот обучен.

Занятия - не расписание, а слои. Каждое знает, когда ему можно (в мире, в бою или
всегда), насколько срочно и как часто; бот раздаёт им управление в одном цикле
(magic_bots/bot.py), и срочное перебивает всё остальное.

Подключаются по имени - так они и записаны в config.json:

    {"count": 3, "do": {"arena": {"any_level": false}, "wander": {}}}

Бой в списке не указывают: он не занятие по выбору, а рефлекс, и подключается
всегда - хоть на арене, хоть если напали посреди дороги. Настроить его всё же
можно, указав "fight" со своими значениями.
"""
from magic_bots.activities.arena import ArenaSignup
from magic_bots.activities.base import Activity
from magic_bots.activities.dungeon import Dungeon
from magic_bots.activities.fighting import Fighting
from magic_bots.activities.wandering import Wandering

KINDS = {cls.key: cls for cls in (Fighting, ArenaSignup, Dungeon, Wandering)}

# порядок важен: кто выше, тот и получает управление первым. Бой впереди всех,
# прогулка последняя - она никуда не торопится
ORDER = [Fighting.key, ArenaSignup.key, Dungeon.key, Wandering.key]

CHOICES = [key for key in ORDER if key != Fighting.key]


def build(wanted):
    """Занятия по описанию из config.json.

    Принимает и словарь с настройками, и просто список имён:

        {"arena": {"humans": 2}, "wander": {}}
        ["arena", "wander"]
    """
    if isinstance(wanted, (list, tuple, set)):
        wanted = {key: {} for key in wanted}
    wanted = dict(wanted or {})

    unknown = [key for key in wanted if key not in KINDS]
    if unknown:
        raise ValueError("занятий с такими именами нет: %s; есть: %s"
                         % (", ".join(sorted(unknown)), ", ".join(sorted(KINDS))))

    out = [Fighting(wanted.get(Fighting.key))]
    for key in ORDER:
        if key != Fighting.key and key in wanted:
            out.append(KINDS[key](wanted[key]))
    return out


def names(activities):
    """Как назвать набор занятий в логе и в панели."""
    return ", ".join(activity.name for activity in activities)


def defaults(key):
    """Настройки занятия и их значения по умолчанию - для панели."""
    return dict(KINDS[key].defaults)
