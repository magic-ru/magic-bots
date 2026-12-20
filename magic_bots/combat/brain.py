"""Что бот делает в свой ход.

Порядок такой же, как у человека: отыграть роль класса, сблизиться, ударить.
Очки перемещения (mp) тратятся на шаги, очки действия (ap) - на способности,
цена и дальность лежат в самой способности.
"""
from magic_bots.human import Human
from magic_bots.combat.abilities import Ability
from magic_bots.combat.aiming import aim_points, covered, sight_clear
from magic_bots.world import Field, distance, neighbours

MAX_STRIKES = 12          # больше действий за ход всё равно не бывает
PLACE_BLUE, PLACE_RED = 3, 4   # свойства клеток, отведённых под расстановку команд


def turn_key(client):
    return client.battle, client.round


def in_turn(client, turn):
    return client.my_turn and turn_key(client) == turn


def _living(obj):
    hp = (obj.get("stats") or {}).get("hp")
    return hp is None or int(hp or 0) > 0


class Brain:
    def __init__(self, client, log=print, human=None, can_continue=None):
        self.client = client
        self.log = log
        self.human = human or Human()   # сколько медлить между ударами
        self.can_continue = can_continue or (lambda: True)
        self.abilities = []
        self.cooling = {}      # способность -> сколько ходов ещё остывает

    def active(self, turn):
        return self.can_continue() and in_turn(self.client, turn)

    def linger(self, kind):
        """Помедлить перед действием, как медлил бы человек, и послушать сервер."""
        wait = self.human.pause(kind)
        if wait > 0 and self.can_continue():
            self.client.pump(wait)
        return wait > 0

    def learn(self, rows):
        if not rows and self.abilities:
            return                      # пустой ответ - не повод забыть, что умеем
        # порядок выбора: сперва козыри с долгим откатом - расовая бьёт больно,
        # а ждать её потом восемь ходов. Дальше по дешевизне
        self.abilities = sorted((Ability(r) for r in rows or []),
                                key=lambda a: (-a.cooldown, a.ap, -a.max_range))
        if not self.abilities:
            return
        offensive = [a for a in self.abilities if a.offensive]
        self.log("способностей: %d, из них бьющих: %d" % (len(self.abilities), len(offensive)))
        for ability in offensive:
            self.log("  %s" % ability)

    # ---- обстановка --------------------------------------------------------

    def enemies(self):
        """Живые чужие: на арене вокруг и свои, их отличаем по цвету команды."""
        out = []
        for oid, obj, cell in self.client.things("mob", "person"):
            if self.client.color and obj.get("color") == self.client.color:
                continue
            if not _living(obj):
                continue
            out.append((oid, obj, cell))
        return out

    def occupied(self):
        """Клетки, занятые кем-то живым: сквозь них не пройти и не выстрелить."""
        return {cell for _, obj, cell in self.client.things("mob", "person", "npc") if _living(obj)}

    def pick_target(self, me):
        """Кого бить: раненого добить выгоднее, но и бежать через полполя незачем."""
        candidates = self.enemies()
        if not candidates:
            return None

        def worth(row):
            _, obj, cell = row
            stats = obj.get("stats") or {}
            hp = int(stats.get("hp") or 0)
            max_hp = int(stats.get("max_hp") or 0)
            share = (float(hp) / max_hp) if hp and max_hp else 1.0
            return (distance(me, cell) + share * 4, distance(me, cell))

        return min(candidates, key=worth)

    def of_kind(self, kind, ap, mp=0):
        """Доступная способность нужного рода: не остывает и по карману."""
        rage = int((self.client.stats or {}).get("rage") or 0)
        for ability in self.abilities:
            if ability.kind != kind or self.cooling.get(ability.id, 0) > 0:
                continue
            if ability.ap <= ap and ability.mp <= mp and ability.rage <= rage:
                return ability
        return None

    def farthest_reach(self):
        """Самая дальнобойная из бьющих - по ней и считаем, куда подходить."""
        reach = [a for a in self.abilities if a.offensive]
        return max(reach, key=lambda a: a.max_range) if reach else None

    # ---- расстановка -------------------------------------------------------

    def place(self, field):
        """Закончить расстановку.

        Место выбирать не пробуем: сервер и так ставит на свободную клетку своей
        стороны, а перестановка только задерживает начало боя - пока её не
        закроют, все ждут таймаута.
        """
        if self.can_continue():
            self.client.place_finish()
            self.log("расстановку пропускаю")

    # ---- ход ---------------------------------------------------------------

    def take_turn(self, field):
        client = self.client
        turn = turn_key(client)
        if not self.active(turn):
            return
        # очки и клетку берём свежие: за чужие ходы всё меняется, а по старым
        # цифрам сервер отклонит и шаг, и удар
        client.ask_room()
        if not self.active(turn):
            return
        me = client.refresh_self()
        if not self.active(turn):
            return
        if not me:
            self.log("не знаю, где стою - пропускаю ход")
            return

        for key in list(self.cooling):      # откаты укорачиваются с каждым ходом
            self.cooling[key] -= 1
            if self.cooling[key] <= 0:
                del self.cooling[key]

        self.log("ход: стою %s, ОП %s, ОД %s, ярость %s" %
                 (me, (client.stats or {}).get("mp"), (client.stats or {}).get("ap"),
                  (client.stats or {}).get("rage")))

        target = self.pick_target(me)
        if not target:
            self.log("противников не вижу, обновляю комнату")
            if not self.active(turn):
                return
            client.ask_room(2.0)
            if not self.active(turn):
                return
            me = client.refresh_self() or me
            if not self.active(turn):
                return
            target = self.pick_target(me)
        if not target:
            self.log("противников по-прежнему нет")
            return

        oid, obj, cell = target
        self.log("цель: %s на %s" % (obj.get("name") or oid, cell))

        if client.room.get("map"):
            field = Field.from_room(client.room)
        field.blocked = self.occupied()
        self.support(field, me, cell)
        if not self.active(turn):
            return
        me = client.my_cell() or me
        target = self.pick_target(me)
        if not target:
            return
        _, _, cell = target
        field.blocked = self.occupied()
        me = self.approach(field, me, cell)
        if me is None or not self.active(turn):
            return
        if not self.strike(me, cell, field) and self.active(turn):
            self.hide_and_trap(field, me, cell)

    # ---- роль класса -------------------------------------------------------

    def support(self, field, me, target):
        """То, что делают до драки: шаман выпускает духа и ставит тотем.

        Духа - в сторону врага, чтобы сразу шёл драться; тотем за спину: он лечит
        и усиливает в радиусе десяти клеток, так что у линии боя ему стоять
        незачем, а сломать его там могут.
        """
        client = self.client
        turn = turn_key(client)
        for kind in ("summon", "totem"):
            if not self.active(turn):
                return
            ap = int((client.stats or {}).get("ap") or 0)
            mp = int((client.stats or {}).get("mp") or 0)
            ability = self.of_kind(kind, ap, mp)
            if not ability:
                continue
            spot = self.spot_for(field, me, target, kind)
            if not spot:
                continue
            self.log("ставлю %s на %s" % (ability.name, spot))
            mark = client.stats_n
            if not self.active(turn):
                return
            client.use_ability(ability.id, spot, slot_id=ability.slot)
            client.until(lambda: client.stats_n != mark or not self.active(turn), 1.5)
            if not self.active(turn):
                return
            client.refresh_self()
            if not self.active(turn):
                return
            if int((client.stats or {}).get("ap") or 0) < ap:
                self.cooling[ability.id] = ability.cooldown or 1
            else:
                self.log("не встало, в этот ход больше не пробую")
                self.cooling[ability.id] = 1

    def spot_for(self, field, me, target, kind):
        """Свободная клетка рядом: духу поближе к врагу, тотему - подальше."""
        busy = self.occupied()
        free = [cell for _, cell in neighbours(me, straight=False)
                if field.free(cell) and cell not in busy]
        if not free:
            return None
        if kind == "summon":
            return min(free, key=lambda c: distance(c, target))
        return max(free, key=lambda c: distance(c, target))

    def hide_and_trap(self, field, me, target):
        """Чем закончить ход, если ударить не вышло.

        Маскировка спадает от любого действия, поэтому уходить в неё имеет смысл
        последним делом. Мину ставим между собой и врагом - на неё ещё надо прийти.
        """
        client = self.client
        turn = turn_key(client)
        if not self.active(turn):
            return
        ap = int((client.stats or {}).get("ap") or 0)
        mp = int((client.stats or {}).get("mp") or 0)

        trap = self.of_kind("place", ap, mp)
        if trap and distance(me, target) > 2:
            step = self.step_toward(field, me, target)
            if step:
                self.log("ставлю %s на %s - враг сюда и пойдёт" % (trap.name, step[1]))
                mark = client.stats_n
                if not self.active(turn):
                    return
                client.use_ability(trap.id, step[1], slot_id=trap.slot)
                client.until(lambda: client.stats_n != mark or not self.active(turn), 1.5)
                if not self.active(turn):
                    return
                client.refresh_self()
                if not self.active(turn):
                    return
                self.cooling[trap.id] = trap.cooldown or 1
                ap = int((client.stats or {}).get("ap") or 0)
                mp = int((client.stats or {}).get("mp") or 0)

        hide = self.of_kind("self", ap, mp)
        if hide:
            self.log("ухожу в %s до конца хода" % hide.name)
            mark = client.stats_n
            if not self.active(turn):
                return
            client.use_ability(hide.id, me, slot_id=hide.slot)
            client.until(lambda: client.stats_n != mark or not self.active(turn), 1.5)
            if self.active(turn):
                self.cooling[hide.id] = hide.cooldown or 1

    # ---- сближение ---------------------------------------------------------

    def approach(self, field, me, target):
        """Занимаем позицию для удара или сближаемся, если цель далеко."""
        client = self.client
        mp = int((client.stats or {}).get("mp") or 0)
        weapon = self.farthest_reach()
        # без способностей всё равно идём к врагу: стоять столбом посреди боя
        # незачем, а к следующему ходу пригодится быть рядом
        reach = weapon.max_range if weapon else 1
        gap = distance(me, target)
        if mp <= 0:
            if gap > reach:
                self.log("очки перемещения кончились, стою")
            return me

        path = None
        if weapon and gap <= reach + 1:
            ap = int((client.stats or {}).get("ap") or 0)
            rage = int((client.stats or {}).get("rage") or 0)
            if self.choose_shot(me, ap, mp, rage, (), field):
                return me
            for code, cell in neighbours(me):
                if field.free(cell) and self.choose_shot(cell, ap, mp - 1, rage, (), field):
                    path, finish = str(code), cell
                    break
        if path is None:
            if gap <= reach:
                return me
            path, finish = field.route(me, target, limit=mp, stop_next_to=True)
        if not path:
            jumped = self.jump(field, me, target, mp)
            if jumped:
                return jumped
            self.log("дороги к цели нет")
            return me

        self.log("иду %s -> %s путём %s" % (me, finish, path))
        now = self.confirmed_move(me, finish, path, 2.5)
        if now is None:
            return None
        if now != me:
            self.log("дошёл до %s" % (now,))
            return now

        # длинный путь мог не понравиться серверу - пробуем по одному шагу
        self.log("длинный путь не принят, иду по шагу")
        for _ in range(mp):
            if int((client.stats or {}).get("mp") or 0) <= 0:
                break
            step = self.step_toward(field, now, target)
            if not step:
                break
            code, cell = step
            moved = self.confirmed_move(now, cell, str(code), 1.5)
            if moved is None:
                return None
            if moved == now:
                self.log("шаг %s в %s тоже не прошёл" % (code, cell))
                return now
            now = moved
            if distance(now, target) <= reach:
                break
        return now

    def confirmed_move(self, start, finish, path, timeout):
        client = self.client
        turn = turn_key(client)
        mark = client.pos_n

        def answered():
            return (client.pos_n != mark or client.my_cell() not in (start, None)
                    or not self.active(turn))

        if not self.active(turn):
            return None
        client.move(start, finish, path)
        if not client.until(answered, timeout):
            if not self.active(turn):
                return None
            client.send("CHARPOSITION", {})
            if not client.until(answered, 1.0):
                return None
        return client.my_cell() if self.active(turn) else None

    def jump(self, field, me, target, mp):
        """Прыжок мага сквозь препятствия: тоже ест очки хода."""
        client = self.client
        turn = turn_key(client)
        ability = self.of_kind("teleport", int((client.stats or {}).get("ap") or 0), mp)
        if not ability:
            return None
        busy = self.occupied()
        best = None
        for cell, value in (field.property or {}).items():
            if value < 2 or cell in busy or cell == me:
                continue
            if distance(me, cell) > ability.max_range:
                continue
            gap = distance(cell, target)
            if best is None or gap < best[0]:
                best = (gap, cell)
        if not best or best[0] >= distance(me, target):
            return None
        self.log("прыгаю в %s" % (best[1],))
        mark = client.stats_n
        if not self.active(turn):
            return None
        client.use_ability(ability.id, best[1], slot_id=ability.slot)
        client.until(lambda: client.stats_n != mark or not self.active(turn), 1.5)
        if not self.active(turn):
            return None
        self.cooling[ability.id] = ability.cooldown or 1
        now = client.refresh_self()
        return (now or me) if self.active(turn) else None

    def step_toward(self, field, me, target):
        """Один шаг в сторону цели по свободной клетке."""
        best = None
        for code, cell in neighbours(me):
            if not field.free(cell):
                continue
            gap = distance(cell, target)
            if best is None or gap < best[0]:
                best = (gap, code, cell)
        if not best or best[0] >= distance(me, target):
            return None
        return best[1], best[2]

    # ---- удары -------------------------------------------------------------

    def strike(self, me, target, field=None):
        """Бьём, пока хватает очков и есть чем.

        Для каждой способности ищем не саму цель, а лучшую точку удара: по
        площади выгоднее накрыть двоих, линия прошивает насквозь, а прицел вида
        Cross бьёт только вдоль осей.

        Возвращает, вышло ли ударить хоть раз: если нет, ход стоит закончить
        чем-то другим - миной или маскировкой.
        """
        client = self.client
        turn = turn_key(client)
        used = set()
        landed = False
        for _ in range(MAX_STRIKES):
            if not self.active(turn):
                return landed
            ap = int((client.stats or {}).get("ap") or 0)
            mp = int((client.stats or {}).get("mp") or 0)
            rage = int((client.stats or {}).get("rage") or 0)
            shot = self.choose_shot(me, ap, mp, rage, used, field)
            if not shot:
                if ap > 0:
                    self.log("бить нечем: очков %d, до цели %d" % (ap, distance(me, target)))
                return landed

            if self.linger("hit"):
                if not self.active(turn):
                    return landed
                me = client.my_cell() or me
                ap = int((client.stats or {}).get("ap") or 0)
                mp = int((client.stats or {}).get("mp") or 0)
                rage = int((client.stats or {}).get("rage") or 0)
                shot = self.choose_shot(me, ap, mp, rage, used, field)
                if not shot:
                    return landed
            ability, spot, hits = shot
            note = ", накроет %d" % hits if hits > 1 else ""
            self.log("бью: %s в %s (ОД %d%s)" % (ability.name, spot, ap, note))
            mark = client.stats_n
            if not self.active(turn):
                return landed
            client.use_ability(ability.id, spot, slot_id=ability.slot)
            updated = client.until(lambda: client.stats_n != mark or not self.active(turn), 1.5)
            if not self.active(turn):
                return landed
            client.refresh_self()
            if not self.active(turn):
                return landed

            costs = [(key, before) for key, before in (("ap", ap), ("mp", mp), ("rage", rage))
                     if getattr(ability, key) > 0]
            if costs:
                accepted = any(int((client.stats or {}).get(key) or 0) < before for key, before in costs)
            else:
                # Бесплатное действие не повторяем: расхода для подтверждения нет.
                used.add(ability.id)
                accepted = updated or client.stats_n != mark
            if not accepted:
                self.log("удар не прошёл, пробую другое")
                used.add(ability.id)
                continue

            landed = True
            if ability.cooldown:
                self.cooling[ability.id] = ability.cooldown
                self.log("%s остынет через %d хода" % (ability.name, ability.cooldown))
        self.log("хватит на этот ход")
        return landed

    def choose_shot(self, me, ap, mp, rage, used, field):
        """Способность и клетка под удар: сначала то, что накроет больше."""
        busy = self.occupied()
        enemies = [cell for _, _, cell in self.enemies()]

        best = None
        for ability in self.abilities:
            if ability.id in used or self.cooling.get(ability.id, 0) > 0:
                continue
            if not ability.offensive or ability.ap > ap or ability.mp > mp or ability.rage > rage:
                continue
            for spot in aim_points(ability, me, enemies, field):
                if ability.needs_sight and not sight_clear(me, spot, busy):
                    continue
                hits = covered(ability, me, spot, enemies)
                # накрыть двоих важнее, чем поберечь козырь, но при равном числе
                # целей идёт тот, у кого откат длиннее: ждать его дольше всех
                mark = (hits, ability.cooldown, -ability.ap)
                if best is None or mark > best[0]:
                    best = (mark, ability, spot, hits)
                break
        if not best:
            return None
        return best[1], best[2], best[3]
