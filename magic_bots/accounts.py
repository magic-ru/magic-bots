"""Список ботов.

Аккаунты держим в accounts.txt, по строке на бота:

    mwb1@game.com:пароль
    mwb2@game.com:пароль  # заметка себе: этот одет
    test3
    # строка целиком с решётки - выключенный аккаунт, его пропускаем

Если пароль не указан, он совпадает с логином - так заведены первые тестовые
аккаунты. Ни классов, ни уровней здесь нет: и то, и другое бот узнаёт у сервера
при входе, поэтому один и тот же список годится для персонажей любого уровня.
"""
from magic_bots.files import atomic_write

ACCOUNTS_FILE = "accounts.txt"

SAMPLE = """# по строке на бота: логин или логин:пароль
# пароль не указан - считается, что он совпадает с логином
# после « #» можно писать заметку, на вход она не идёт

# mwb1@game.com:слово  # этот одет
# test3
"""


def bare(line):
    """Строка без заметки: что после « #», писано для человека, а не для сервера."""
    return line.split(" #", 1)[0].strip()


def ensure(path=ACCOUNTS_FILE):
    """Завести заготовку списка, если файла ещё нет. Говорит, создан ли он.

    Свой accounts.txt в репозитории не лежит, так что на новом месте первый
    запуск оставляет пустой список с примером формата.
    """
    try:
        with open(path, "x", encoding="utf-8") as out:
            out.write(SAMPLE)
    except FileExistsError:
        return False
    return True


def load(path=ACCOUNTS_FILE):
    """Пары (логин, пароль) из файла, по первому вхождению логина."""
    return parse(read(path))


def parse(text):
    out = {}
    for line in text.split("\n"):
        line = bare(line)
        if not line or line.startswith("#"):
            continue
        login, _, password = line.partition(":")
        login = login.strip()
        if login and not any(char.isspace() for char in login):
            out.setdefault(login, password.strip() or login)
    return list(out.items())


def read(path=ACCOUNTS_FILE):
    """Файл как есть: панель правит его текстом, в том же виде, что и руками."""
    try:
        with open(path, encoding="utf-8") as src:
            return src.read()
    except FileNotFoundError:
        return ""


def write(text, path=ACCOUNTS_FILE):
    """Записать список. Возвращает, сколько в нём ботов.

    Строки проверяем, пока не поздно: пустой логин или пробел внутри - это
    опечатка, и лучше сказать о ней сразу, чем выпустить бота, которого сервер
    не пустит.
    """
    lines = []
    logins = set()
    for number, line in enumerate((text or "").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            lines.append(line)
            continue
        login = bare(line).partition(":")[0]
        if not login:
            raise ValueError("строка %d: не разобрать логин" % number)
        if any(char.isspace() for char in login):
            raise ValueError("строка %d: в логине пробел" % number)
        logins.add(login)
        lines.append(line)
    atomic_write(path, "\n".join(lines) + ("\n" if lines else ""))
    return len(logins)


def logins(path=ACCOUNTS_FILE):
    return [login for login, _ in load(path)]


def password_for(login, path=ACCOUNTS_FILE):
    for name, password in load(path):
        if name == login:
            return password
    return login
