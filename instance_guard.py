"""Process-level lock shared by all supported bot entry points (Termux/Linux)."""
from __future__ import annotations

import fcntl
import os
import sys
from pathlib import Path
from typing import TextIO

_LOCK_HANDLE: TextIO | None = None


def acquire_bot_lock() -> None:
    """Hold a non-blocking lock for this process lifetime; refuse a second bot."""
    global _LOCK_HANDLE
    if _LOCK_HANDLE is not None:
        return

    path = Path(os.path.expanduser("~/.neiborhelp_bot.lock"))
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Другой экземпляр бота уже запущен; второй запуск отменён.", file=sys.stderr)
        handle.close()
        raise SystemExit(73)

    handle.seek(0)
    handle.truncate()
    handle.write(f"pid={os.getpid()}\n")
    handle.flush()
    _LOCK_HANDLE = handle  # Keep the descriptor open: the OS releases the lock on exit.
