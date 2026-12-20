"""Настройки: config.json в корне.

Один файл на всё - адрес панели, адрес игрового сервера, составы. Его читает
main.py при запуске и пишет панель, когда нажимают «Сохранить», поэтому после
перезапуска боты поднимаются такими же, какими их оставили.

Чего в файле нет, берётся из DEFAULTS: урезанный config.json тоже годится, а
пустого файла хватит, чтобы всё завелось. Нет и файла - заводим его сами, чтобы
на новом месте было что править.
"""
import copy
import json
import math
import os
import secrets
import threading

from magic_bots import human
from magic_bots.files import atomic_write

CONFIG_FILE = "config.json"

DEFAULTS = {
    # панель слушает на всех адресах: на сервере она нужна снаружи, а закрыта
    # ключом, который заводится сам. Нужна только своей машине - ставь 127.0.0.1
    "web": {"host": "0.0.0.0", "port": 8080, "token": ""},
    "game": {"host": "31.42.188.165", "port": 4443, "char": 0},
    "accounts": "accounts.txt",
    "humanize": dict(human.DEFAULTS),   # как медлить и говорить: общее на весь флот
    "skip": [],              # логины, которых не выпускать: за них играют сами
    "autostart": True,       # выпускать ботов сразу при запуске
    "minutes": 0,            # сколько работать; 0 - без предела
    "start_pause": 1.5,      # пауза между входами, чтобы не толпиться
    "squads": [
        {"count": 3, "do": {"arena": {}}},
        {"count": 6, "do": {"wander": {}, "arena": {}}},
    ],
}


def load(path=CONFIG_FILE):
    """Настройки из файла, дополненные значениями по умолчанию.

    Файла нет - записываем настройки по умолчанию: свой config.json в репозитории
    не лежит, и первый запуск на новом месте заводит его сам. Заодно следим за
    ключом от панели: нет его - придумываем и дописываем, чтобы панель не осталась
    открытой по недосмотру.
    """
    config = copy.deepcopy(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as src:
            saved = json.load(src, parse_float=_finite_float, parse_constant=_finite_float)
    except FileNotFoundError:
        saved = {}
    except (OSError, ValueError) as exc:
        raise ValueError("%s не читается: %s" % (path, exc)) from exc
    if not isinstance(saved, dict):
        raise ValueError("%s должен содержать объект JSON" % path)
    merge(config, saved)
    _check_sections(config)
    if not config["web"].get("token"):
        config["web"]["token"] = new_token()
        try:
            save(config, path)
        except OSError as exc:
            raise ValueError("%s не сохраняется: %s" % (path, exc)) from exc
    return config


def new_token():
    """Ключ к панели: длинный, без разделителей, копируется одним двойным щелчком."""
    return secrets.token_hex(16)


def merge(base, saved):
    """Дополнить base тем, что задано в saved. Списки подменяются целиком."""
    if saved is None:
        return base
    if not isinstance(saved, dict):
        raise ValueError("настройки должны быть объектом JSON")
    for key, value in saved.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge(base[key], value)
        else:
            base[key] = value
    return base


def server(path=CONFIG_FILE):
    """Адрес игрового сервера из настроек: (хост, порт).

    Сервера у этой игры разные - Magic World, Magic Quest, что поднимут дальше, -
    а протокол один, так что переезд сводится к паре строк в config.json. Отдельно
    от load, потому что инструментам весь остальной конфиг ни к чему.
    """
    game = load(path).get("game") or {}
    return (game.get("host") or DEFAULTS["game"]["host"],
            int(game.get("port") or DEFAULTS["game"]["port"]))


def save(config, path=CONFIG_FILE):
    text = json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False)
    atomic_write(path, text + "\n")
    return path


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("неподходящее число в настройках")
    return number


def _number(value, field, *, whole=False, minimum=0, maximum=None):
    try:
        number = int(value) if whole else _finite_float(value)
        if (isinstance(value, bool) or (whole and isinstance(value, float) and value != number)
                or not math.isfinite(number) or number < minimum
                or (maximum is not None and number > maximum)):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ValueError("неверное число в поле «%s»" % field) from None
    return number


def _check_sections(config):
    for name in ("web", "game", "humanize"):
        section = config.get(name, {})
        if not isinstance(section, dict) and (name == "web" or section is not None):
            raise ValueError("раздел «%s» должен быть объектом JSON" % name)
    accounts_path = config.get("accounts")
    if accounts_path is not None and not isinstance(accounts_path, (str, os.PathLike)):
        raise ValueError("путь к списку аккаунтов должен быть строкой")
    skip = config.get("skip")
    if skip is not None and (not isinstance(skip, (list, tuple, set))
                             or any(not isinstance(login, str) for login in skip)):
        raise ValueError("пропускаемые аккаунты должны быть списком логинов")
    for name in ("web", "game"):
        section = config.get(name) or {}
        host, port = section.get("host"), section.get("port")
        if host is not None and not isinstance(host, str):
            raise ValueError("адрес «%s» должен быть строкой" % name)
        if port not in (None, ""):
            _number(port, name + ".port", whole=True, maximum=65535)
    token = config.get("web", {}).get("token")
    if token is not None and not isinstance(token, str):
        raise ValueError("ключ панели должен быть строкой")
    char = (config.get("game") or {}).get("char")
    if char not in (None, ""):
        _number(char, "game.char", whole=True, minimum=-1)


def _check_human(options):
    for key, value in human.Human(options).options.items():
        field = "humanize." + key
        if isinstance(human.DEFAULTS[key], bool):
            if not isinstance(value, bool):
                raise ValueError("поле «%s» должно быть переключателем" % field)
            continue
        if value in (None, ""):
            continue
        if not isinstance(value, (int, float, list, tuple)):
            raise ValueError("поле «%s» должно быть интервалом или числом" % field)
        endpoints = value if isinstance(value, (list, tuple)) else (value,)
        for endpoint in endpoints:
            _number(0 if endpoint in (None, "") else endpoint,
                    field, maximum=threading.TIMEOUT_MAX * 1000)


def _check_activities(wanted):
    from magic_bots import activities

    if isinstance(wanted, dict):
        for key, options in wanted.items():
            if not isinstance(key, str) or (options is not None and not isinstance(options, dict)):
                raise ValueError("занятию нужен объект настроек")
    elif wanted is not None and (not isinstance(wanted, (list, tuple, set))
                                 or any(not isinstance(key, str) for key in wanted)):
        raise ValueError("занятия должны быть списком имён или объектом настроек")

    for activity in activities.build(wanted):
        for key, value in activity.options.items():
            field = activity.key + "." + key
            default = activity.defaults[key]
            if isinstance(default, bool):
                if not isinstance(value, bool):
                    raise ValueError("поле «%s» должно быть переключателем" % field)
            elif isinstance(default, (int, float)):
                _number(value, field, whole=isinstance(default, int))
            elif key == "levels":
                if value is None:
                    continue
                if not isinstance(value, (list, tuple)) or len(value) > 2:
                    raise ValueError("уровни подземелья должны быть парой границ")
                limits = [_number(item, field, whole=True) for item in value]
                if len(limits) == 2 and limits[1] and limits[0] > limits[1]:
                    raise ValueError("уровни подземелья заданы в обратном порядке")
            elif key == "pause":
                if (not isinstance(value, (list, tuple)) or len(value) != 2
                        or any(not isinstance(item, (int, float)) for item in value)):
                    raise ValueError("пауза прогулки должна быть парой чисел")
                for item in value:
                    _number(item, field)
            elif isinstance(default, str) and value is not None and not isinstance(value, str):
                raise ValueError("поле «%s» должно быть строкой" % field)
            elif default is None and value is not None and not isinstance(value, (str, int)):
                raise ValueError("поле «%s» должно быть идентификатором" % field)


def _check_minutes(value):
    if value is None or value == "":
        return
    try:
        minutes = int(value)
        if (isinstance(value, bool) or (isinstance(value, float) and value != minutes)
                or minutes < 0 or not math.isfinite(minutes * 60)):
            raise ValueError
    except (TypeError, ValueError, OverflowError):
        raise ValueError("длительность должна быть целым числом минут от нуля") from None


def check(config):
    """Проверить параметры запуска, составы и их занятия.

    Занятия сами ругаются на незнакомую настройку, так что опечатка в config.json
    видна сразу, а не через полчаса работы.
    """
    _check_sections(config)
    _check_human(config.get("humanize"))
    if not isinstance(config.get("autostart", DEFAULTS["autostart"]), bool):
        raise ValueError("автозапуск должен быть включён или выключен")
    _check_minutes(config.get("minutes"))
    pause = config.get("start_pause")
    if pause is not None and pause != "":
        try:
            if isinstance(pause, bool) or not 0 <= float(pause) <= threading.TIMEOUT_MAX:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            raise ValueError("неверная пауза между запусками в секундах") from None

    squads = config.get("squads") or []
    if not isinstance(squads, (list, tuple)):
        raise ValueError("составы должны быть списком")
    if not squads:
        raise ValueError("в настройках нет ни одного состава")
    for number, squad in enumerate(squads, 1):
        if not isinstance(squad, dict):
            raise ValueError("состав %d должен быть объектом JSON" % number)
        try:
            count = squad.get("count")
            _number(0 if count in (None, "") else count, "count", whole=True)
            _check_minutes(squad.get("minutes"))
            _check_activities(squad.get("do"))
        except ValueError as exc:
            raise ValueError("состав %d: %s" % (number, exc))
    return config
