"""Кто ждёт похода и кому звать в группу.

В подземелье пускают группой, а собирает её сервер: один зовёт, остальные
соглашаются. Соглашаться просто - пришло приглашение, ответил «да». А вот зовущий
должен быть один: начни звать все разом, и каждый окажется лидером своей группы
из одного себя.

Поэтому боты держат общую на весь процесс тетрадку: кто стоит у входа и ждёт
попутчиков, и кто из них сейчас зовёт. Роль зовущего не закреплена - как в
наблюдателе за аренами: пока он зовёт вовремя, она его, а стоит ему уйти в бой,
её подхватит первый свободный.

Живой игрок ботам не помеха: его приглашение они примут так же, как приглашение
своего, и пойдут в подземелье с ним.
"""
import threading
import time

MIN_SIZE = 2      # вдвоём - уже группа, можно идти
MAX_SIZE = 5      # больше пяти сервер в группу не берёт
WAITER_STALE = 30.0


def fit(size):
    """Размер группы в тех пределах, что принимает сервер."""
    return max(MIN_SIZE, min(MAX_SIZE, int(size or MIN_SIZE)))


class Party:
    def __init__(self):
        self.lock = threading.Lock()
        self.beaten = {}      # чей поход закончен: ключ -> (отмечен, истекает)
        self.waiting = {}     # логин -> {"uid", "world", "since", "seen", "free"}
        self.callers = {}     # подземелье -> (кто зовёт, когда)

    # ---- ожидание ----------------------------------------------------------

    def wait(self, login, uid, world, free=True):
        """Встать у входа и ждать попутчиков. Сколько уже ждём, сек."""
        now = time.monotonic()
        with self.lock:
            one = self.waiting.get(login)
            if not one or one["world"] != world:
                one = self.waiting[login] = {"world": world, "since": now}
            one["uid"] = str(uid)
            one["free"] = free
            one["seen"] = now
            return now - one["since"]

    def gone(self, login):
        """Ушёл: вошёл в подземелье, оборвалась связь или занялся другим."""
        with self.lock:
            one = self.waiting.pop(login, None)
            if one and self.callers.get(one["world"], (None,))[0] == login:
                del self.callers[one["world"]]

    def mates(self, login):
        """Свободные попутчики в то же подземелье: [(логин, uid)]."""
        now = time.monotonic()
        with self.lock:
            mine = self.waiting.get(login)
            if not mine or now - mine["seen"] >= WAITER_STALE:
                return []
            return [(name, one["uid"]) for name, one in self.waiting.items()
                    if name != login and one["world"] == mine["world"] and one["free"]
                    and now - one["seen"] < WAITER_STALE]

    def crowd(self, login):
        return len(self.mates(login)) + 1

    # ---- пройдено ----------------------------------------------------------

    def mark_beaten(self, key, keep=600.0):
        """Босса добили. Заодно забываем то, что помечено давно.

        Труп босса видит только тот, кто дошёл до последней комнаты, а выходить
        пора всем: остальные могли отстать или лечиться у входа, и без этой
        отметки они пошли бы искать стража, которого уже нет.
        """
        now = time.monotonic()
        with self.lock:
            self.beaten[key] = now, now + keep
            for old in [k for k, (_, expires) in self.beaten.items() if now > expires]:
                del self.beaten[old]

    def is_beaten(self, key, since=0.0):
        with self.lock:
            marker = self.beaten.get(key)
            if marker is None:
                return False
            at, expires = marker
            if time.monotonic() > expires:
                del self.beaten[key]
                return False
            return at >= since

    # ---- кому звать --------------------------------------------------------

    def calling(self, login, stale=15.0):
        """Этому ли боту звать остальных.

        Зовёт один: если звать разом, каждый станет лидером своей группы из
        одного себя, и в подземелье не пойдёт никто.
        """
        now = time.monotonic()
        with self.lock:
            one = self.waiting.get(login)
            if not one or now - one["seen"] >= WAITER_STALE:
                return False
            world = one["world"]
            caller, called = self.callers.get(world, (None, 0.0))
            if caller not in (None, login) and now - called < stale:
                return False
            self.callers[world] = login, now
            return True
