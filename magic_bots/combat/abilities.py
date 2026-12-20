"""Способности бота: разбор книги заклинаний и запас на диске.

Сервер присылает книгу в GETSPELLBOOK: у каждой способности своя цена, дальность
и вид прицела, и у разных расы с классом они свои. Поэтому список не зашит в код,
а разбирается из того, что пришло.

Загвоздка в том, что в боевой комнате сервер отдаёт книгу пустой, а способности
никуда не делись. Снятую однажды в мирной комнате книгу держим в spells/, и в бою
берём оттуда.
"""
import json
import os
import time

SPELLS_DIR = "spells"


class Ability:
    """Способность из книги заклинаний."""

    def __init__(self, row):
        self.raw = row
        self.id = str(row.get("ability_id"))
        self.name = (row.get("name") or self.id).strip()
        self.slot = row.get("slot_id")

        aim = row.get("aim") or {}
        self.min_range = int(aim.get("min_distance") or 0)
        self.max_range = int(aim.get("max_distance") or 0)
        self.aim_class = aim.get("class") or "Point"

        aoe = row.get("aoe") or {}
        self.aoe_class = aoe.get("class") or "Point"
        self.aoe_range = int(aoe.get("max_distance") or 0)

        cost = row.get("cost") or {}
        self.ap = int(cost.get("ap") or 0)
        self.mp = int(cost.get("mp") or 0)
        self.rage = int(cost.get("rage") or 0)

        reqs = row.get("reqs") or []
        self.needs_sight = any(isinstance(r, list) and "direct_sight" in r for r in reqs)
        self.hostility = row.get("hostility")
        try:
            self.cooldown = int(row.get("cooldown") or 0)
        except (TypeError, ValueError):
            self.cooldown = 0

        param = row.get("param") or {}
        if param.get("monster"):
            self.kind = "summon"        # дух дерётся сам, его выпускают и забывают
        elif param.get("totem"):
            self.kind = "totem"         # держит бонусы вокруг себя, ломается от ударов
        elif self.hostility == "friendly":
            self.kind = "self"          # маскировка и прочее на себя
        elif param.get("sound") == "teleport":
            self.kind = "teleport"      # прыжок сквозь всё, но тратит и очки хода
        elif self.hostility == "empty":
            self.kind = "place"         # ставится на клетку: мина и подобное
        else:
            self.kind = "attack"

    @property
    def offensive(self):
        return self.kind == "attack" and self.max_range > 0

    def __repr__(self):
        return "<%s ОД=%s дальность %s..%s %s/%s>" % (
            self.name, self.ap, self.min_range, self.max_range, self.aim_class, self.aoe_class)


class Spellbook:
    """Книга одного бота: что прислал сервер плюс запас на диске."""

    def __init__(self, client, login, log=print, ask_every=30.0):
        self.client = client
        self.login = login
        self.log = log
        self.ask_every = ask_every    # как часто переспрашивать, если пришло пусто
        self.spare = []               # то, что лежит на диске
        self.next_ask = 0.0

    def path(self):
        return os.path.join(SPELLS_DIR, "%s.json" % self.login)

    def rows(self):
        """Всё, что известно: свежее с сервера, иначе запас с диска."""
        if self.client.abilities:
            self.keep(self.client.abilities)
            return self.client.abilities
        return self.load()

    def keep(self, rows):
        """Запомнить книгу на диске - в бою её взять больше негде."""
        if not rows or rows == self.spare:
            return
        self.spare = rows
        try:
            os.makedirs(SPELLS_DIR, exist_ok=True)
            with open(self.path(), "w", encoding="utf-8") as out:
                json.dump(rows, out, ensure_ascii=False)
        except OSError as exc:
            self.log("книгу не сохранить: %s" % exc)

    def load(self):
        if self.spare:
            return self.spare
        try:
            with open(self.path(), encoding="utf-8") as src:
                self.spare = json.load(src)
                self.log("книга взята из запаса, %d способностей" % len(self.spare))
        except (OSError, ValueError):
            self.spare = []
        return self.spare

    def ask(self):
        """Переспросить сервер. Возвращает, дошло ли до запроса.

        Сразу после входа в бой книга иногда приходит пустой, поэтому спрашиваем
        снова - но не чаще, чем раз в ask_every, чтобы не долбить сервер.
        """
        if time.time() < self.next_ask:
            return False
        self.next_ask = time.time() + self.ask_every
        self.client.send("GETSPELLBOOK", {})
        return True
