"""Параметры и ожидаемые ответы команд игрового клиента."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Command:
    required: tuple = ()
    optional: tuple = ()
    replies: tuple = ()
    read_only: bool = False
    untagged: tuple = ()
    one_of: tuple = ()
    raw_data: str = "none"
    raw_limit: Optional[int] = None
    check: Optional[Callable] = None

    def payload(self, fields, raw_data=None):
        if fields is not None and not isinstance(fields, Mapping):
            raise TypeError("параметры команды должны быть словарём")
        body = dict(fields or {})
        if any(not isinstance(key, str) or key in ("type", "tag", "raw_data") or key.startswith("_")
               for key in body):
            raise ValueError("служебное поле в параметрах команды")
        missing = [key for key in self.required if key not in body or body[key] is None]
        if missing:
            raise ValueError("нет параметров: " + ", ".join(missing))
        unknown = set(body) - set(self.required + self.optional)
        if unknown:
            raise ValueError("неизвестные параметры: " + ", ".join(sorted(unknown)))
        if self.one_of and not any(body.get(key) is not None for key in self.one_of):
            raise ValueError("нужен один из параметров: " + ", ".join(self.one_of))
        if raw_data is None and self.raw_data == "required":
            raise ValueError("нужно бинарное содержимое")
        if raw_data is not None:
            if self.raw_data == "none" or not isinstance(raw_data, bytes):
                raise ValueError("команде не подходит бинарное содержимое")
            if self.raw_limit is not None and len(raw_data) > self.raw_limit:
                raise ValueError("бинарное содержимое слишком большое")
        if self.check is not None:
            self.check(body)
        return body
