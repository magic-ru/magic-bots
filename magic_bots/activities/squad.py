"""Согласование заявок между ботами.

Состав участников сервер не отдаёт - только счётчик заявок. Поэтому живых считаем
вычитанием: сколько заявок на арене всего минус сколько подали мы сами.

Главное правило: место под живого игрока держим свободным. Пустая арена никого не
приманит, а вот три заявки из четырёх - уже повод записаться. Как только человек
занял место, состав полон и бой начинается; придут ещё - лишние боты уйдут и
освободят места им.

Списки арен зависят от уровня и класса персонажа. Для каждого такого набора
один наблюдатель обновляет общий список и счётчики заявок.
"""
import threading
import time

STARTED = {"RUNNING", "FINISHED", "CANCELLED"}


def as_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


class Squad:
    def __init__(self):
        self.lock = threading.Lock()
        self.arenas = {}     # tourney_id -> что известно об арене
        self.claims = {}     # tourney_id -> логины и подтверждение заявки
        self.visible = {}
        self.watchers = {}

    # ---- наблюдатель -------------------------------------------------------

    def watching(self, login, stale=4.0, *, scope=None):
        """Спрашивать ли этому боту список арен.

        Спрашивает один, остальные берут готовое - иначе сервер получал бы один и
        тот же запрос от каждого бота. Роль не закреплена: пока наблюдатель
        спрашивает вовремя, она его, а стоит ему уйти в долгую ходьбу - её
        подхватит первый свободный.
        """
        now = time.monotonic()
        with self.lock:
            watcher, watched = self.watchers.get(scope, (None, 0.0))
            if watcher not in (None, login) and now - watched < stale:
                return False
            self.watchers[scope] = login, now
            return True

    def stop_watching(self, login):
        with self.lock:
            for scope, (watcher, _) in list(self.watchers.items()):
                if watcher == login:
                    del self.watchers[scope]

    # ---- состояние арен ----------------------------------------------------

    def remember_list(self, rows, scope=None, *, login=None):
        """Заменить список, видимый персонажам того же уровня и класса."""
        with self.lock:
            watcher = self.watchers.get(scope)
            if login is not None and watcher and watcher[0] != login:
                return
            visible = {}
            for row in rows or ():
                if not isinstance(row, dict):
                    continue
                tourney_id = str(row.get("tourney_id") or "")
                if tourney_id:
                    visible[tourney_id] = None
                    shared = {key: value for key, value in row.items() if key != "can_join"}
                    self._update(tourney_id, shared)
            old = self.visible.get(scope, {})
            self.visible[scope] = visible
            for tourney_id in old.keys() - visible.keys():
                self._drop_unknown(tourney_id)

    def _drop_unknown(self, tourney_id):
        if not self.claims.get(tourney_id) and not any(
                tourney_id in visible for visible in self.visible.values()):
            self.arenas.pop(tourney_id, None)

    def _update(self, tourney_id, row):
        known = self.arenas.setdefault(tourney_id, {})
        if row.get("status") == "ADMITTING" and known.get("status") in STARTED:
            return False
        known.update(row)
        return True

    def update(self, row):
        """Что известно об одной арене.

        Дополняем, а не подменяем: в списке приходят уровни и нужное число
        заявок, а в TOURNEYSTATUS - только состояние и счётчик, и затирать
        первое вторым нельзя.
        """
        if not isinstance(row, dict):
            return
        tourney_id = str(row.get("tourney_id") or "")
        if not tourney_id:
            return
        with self.lock:
            return self._update(tourney_id, row)

    def arena(self, tourney_id):
        with self.lock:
            return dict(self.arenas.get(str(tourney_id)) or {})

    def arenas_known(self, scope=None):
        with self.lock:
            ids = self.arenas if scope is None else self.visible.get(scope, ())
            return [dict(self.arenas[tourney_id]) for tourney_id in ids]

    # ---- кто есть кто ------------------------------------------------------

    def humans(self, tourney_id):
        """Сколько среди заявок живых игроков."""
        with self.lock:
            return self._humans(str(tourney_id))

    def _humans(self, tourney_id):
        claims = (self.arenas.get(tourney_id) or {}).get("claims")
        confirmed = sum(self.claims.get(tourney_id, {}).values())
        return max(0, as_int(claims, 0) - confirmed)

    def _wanted(self, tourney_id, keep):
        """Сколько ботов нужно на этой арене.

        Оставляем места живым: пока их нет, занимаем на keep заявок меньше, чем
        нужно для боя. Пришли люди - уступаем места им.
        """
        required = as_int(self.arenas.get(tourney_id, {}).get("req_claims"), 0)
        return max(0, required - max(as_int(keep, 1), self._humans(tourney_id)))

    def may_join(self, login, tourney_id, keep=1):
        """Можно ли этому боту занять место на этой арене."""
        tourney_id = str(tourney_id)
        with self.lock:
            row = self.arenas.get(tourney_id, {})
            if row.get("status") != "ADMITTING":
                return False, "набор на арену закрыт"
            ours = self.claims.get(tourney_id, {})
            if login in ours:
                return True, "заявка уже подана"
            wanted = self._wanted(tourney_id, keep)
            if len(ours) >= wanted:
                return False, "ботов уже %d из нужных %d" % (len(ours), wanted)
            people = self._humans(tourney_id)
            required = as_int(row.get("req_claims"), 0)
            ours[login] = False
            self.claims[tourney_id] = ours
            return True, "занимаю место: живых %d, ботов будет %d из %d" % (
                people, len(ours), required)

    def surplus(self, tourney_id, keep=1):
        """Кого из наших снять: люди пришли за местом или арена опустела."""
        tourney_id = str(tourney_id)
        with self.lock:
            ours = self.claims.get(tourney_id) or []
            if not ours or as_int(self.arenas.get(tourney_id, {}).get("req_claims"), 0) <= 0:
                return [], ""
            wanted = self._wanted(tourney_id, keep)
            extra = len(ours) - wanted
            if extra <= 0:
                return [], ""
            people = self._humans(tourney_id)
            # уходят зашедшие последними - их места и оказались лишними
            return list(ours)[-extra:], "людей %d, ботов нужно %d" % (people, wanted)

    def remember(self, login, tourney_id):
        """Заявка уже была подана - например, до перезапуска."""
        tourney_id = str(tourney_id)
        with self.lock:
            self.claims.setdefault(tourney_id, {})[login] = True

    def dropped(self, login, tourney_id=None):
        with self.lock:
            for known, ours in list(self.claims.items()):
                if tourney_id is not None and known != str(tourney_id):
                    continue
                ours.pop(login, None)
                if not ours:
                    del self.claims[known]
                    self._drop_unknown(known)

    def size(self, tourney_id=None):
        with self.lock:
            if tourney_id is None:
                return sum(len(ours) for ours in self.claims.values())
            return len(self.claims.get(str(tourney_id)) or [])
