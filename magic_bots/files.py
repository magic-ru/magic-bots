"""Запись локальных настроек и аккаунтов."""

import os
import stat
import tempfile
from pathlib import Path


def atomic_write(path, text):
    target = Path(path).resolve()
    try:
        mode = stat.S_IMODE(target.stat().st_mode)
    except FileNotFoundError:
        mode = None

    pending = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                         dir=target.parent, delete=False) as out:
            pending = Path(out.name)
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        if mode is not None:
            pending.chmod(mode)
        os.replace(pending, target)
        pending = None
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)
