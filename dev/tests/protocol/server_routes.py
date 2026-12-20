"""Сопоставить регистрации сервера со штатными командами клиента."""

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


ROLES = ("CB", "Auth", "ZM", "Reg", "Gr", "BM", "Chat", "TM", "SM", "PM", "Hz", "IM", "Stat")
MODULE = re.compile(r"""(?m)^[ \t]*['"]((?:\w+::)+\w+)['"]\s*,""")
HANDLER = re.compile(
    r"(?m)^[ \t]*sub\s+\w+\s*:\s*([A-Z_][A-Z_0-9]*(?:\s+[A-Z_][A-Z_0-9]*)*)\s*(?=[{;])"
)
PLACEHOLDERS = {
    "AUCTION_BUYOUT": "Заглушка боевого процесса. Выкуп проходит через AUCTION_BID.",
    "AUCTION_CANCEL": "Зарегистрированы пересылка ответа и боевая заглушка.",
    "SOUNDLIST": "Маршрут есть, обработчик списка в звуковом процессе отсутствует.",
}
PAYMENT = {"CREDIT", "REALSHOP", "SILENCE_PAY_REMOVE", "XSOLLAMOBILE"}


def status(kind):
    if kind.startswith(("_", "PASSPORT_")) or kind in {"DEFAULT", "POSTBOX_REFRESH_COUNT"}:
        return "internal"
    if "PERIODICAL" in kind:
        return "internal"
    if kind == "HZ_TEST":
        return "diagnostic"
    if kind in PLACEHOLDERS:
        return "placeholder"
    if kind in PAYMENT:
        return "payment"
    return "player"


def report(game_source, outbound):
    root = game_source / "server/lib"
    stock = set(json.loads(outbound.read_text(encoding="utf-8"))["packets"])
    role_counts = {}
    routes = defaultdict(list)

    for role in ROLES:
        modules = set(MODULE.findall((root / (role + ".pm")).read_text(errors="replace")))
        names = set()
        for module in sorted(modules):
            relative = Path(module.replace("::", "/") + ".pm")
            source = (root / relative).read_text(errors="replace")
            source = re.split(r"(?m)^__(?:END|DATA)__\s*$", source, maxsplit=1)[0]
            for match in HANDLER.finditer(source):
                line = source.count("\n", 0, match.start()) + 1
                for kind in match[1].split():
                    names.add(kind)
                    routes[kind].append(f"{role} {relative.as_posix()}:{line}")
        role_counts[role] = {"modules": len(modules), "names": len(names), **Counter(map(status, names))}

    public = {}
    for kind, locations in sorted(routes.items()):
        category = status(kind)
        if category in {"internal", "diagnostic"}:
            continue
        public[kind] = {"status": category, "stock_client": kind in stock, "locations": locations}
        if kind in PLACEHOLDERS:
            public[kind]["note"] = PLACEHOLDERS[kind]

    return {
        "notes": [
            "Подсчёт по модулям, перечисленным в конструкторах серверных процессов.",
            "Маршруты сняты статически. Состояние боевого экземпляра проверяется отдельно.",
            "Служебные и диагностические имена учитываются только числом.",
            "Игровые действия со сменой состояния требуют явного вызова.",
        ],
        "counts": {"distinct_registered_names": len(routes), "stock_client": len(stock),
                   "stock_with_registered_attribute": len(stock & routes.keys()),
                   **Counter(map(status, routes))},
        "roles": role_counts,
        "server_only_player_routes": sorted(kind for kind in public.keys() - stock if status(kind) == "player"),
        "stock_client_without_registered_attribute": sorted(stock - routes.keys()),
        "routes": public,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game_source", type=Path, help="каталог исходников Magic World")
    parser.add_argument("--outbound", type=Path, default=Path(__file__).with_name("client-outbound.json"))
    args = parser.parse_args()
    print(json.dumps(report(args.game_source, args.outbound), ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
