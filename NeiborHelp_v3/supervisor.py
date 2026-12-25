#!/usr/bin/env python3
"""Keep the canonical Telegram bot alive; Ctrl+C is the deliberate stop."""
from __future__ import annotations

import argparse
import fcntl
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Sequence

STOP = threading.Event()
LOCK_HANDLE = None


def acquire_supervisor_lock() -> bool:
    """Allow exactly one watchdog. The lock is released automatically on exit."""
    global LOCK_HANDLE
    lock_path = Path.home() / ".neiborhelp_supervisor.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    LOCK_HANDLE = lock_path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(LOCK_HANDLE.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("Наблюдатель уже запущен; второй запуск не нужен.", flush=True)
        LOCK_HANDLE.close()
        LOCK_HANDLE = None
        return False
    LOCK_HANDLE.seek(0)
    LOCK_HANDLE.truncate()
    LOCK_HANDLE.write(f"pid={os.getpid()}\n")
    LOCK_HANDLE.flush()
    return True


def _on_ctrl_c(_signum, _frame) -> None:
    STOP.set()


def _keep_watchdog(_signum, _frame) -> None:
    # TERM/HUP to the Termux shell/session must not accidentally disable restart.
    # The intentional user stop is Ctrl+C (SIGINT), which is handled separately.
    print("Получен сигнал завершения сессии; наблюдатель продолжает работу.", flush=True)


def _stop_child(child: subprocess.Popen, grace: float = 8.0) -> None:
    if child.poll() is not None:
        return
    try:
        os.killpg(child.pid, signal.SIGINT)
    except ProcessLookupError:
        return
    try:
        child.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            child.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()


def supervise(
    command: Sequence[str],
    cwd: Path,
    *,
    retry_delay: float = 2.0,
    max_retry_delay: float = 60.0,
    max_restarts: int | None = None,
) -> int:
    """Run child repeatedly. max_restarts is a diagnostic/test option; default is unlimited."""
    restarts = 0
    delay = max(0.0, retry_delay)
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"

    while not STOP.is_set():
        print(f"Запускаю бота: {' '.join(command)}", flush=True)
        try:
            child = subprocess.Popen(
                list(command), cwd=str(cwd), env=env, start_new_session=True
            )
        except OSError as exc:
            code = 127
            print(f"Не удалось запустить бота: {exc}", file=sys.stderr, flush=True)
        else:
            while child.poll() is None and not STOP.wait(0.25):
                pass
            if STOP.is_set():
                print("Ctrl+C: останавливаю бота без перезапуска.", flush=True)
                _stop_child(child)
                return 0
            code = child.returncode
            print(f"Процесс бота завершился (код {code}).", flush=True)

        if STOP.is_set():
            return 0
        if max_restarts is not None and restarts >= max_restarts:
            print("Достигнут лимит перезапусков для теста.", flush=True)
            return code or 0

        restarts += 1
        print(f"Перезапуск #{restarts} через {delay:g} сек.", flush=True)
        if STOP.wait(delay):
            print("Ctrl+C: перезапуск отменён.", flush=True)
            return 0
        delay = min(max_retry_delay, max(delay * 2, retry_delay))

    return 0


def _weekly_backup_worker(project: Path) -> None:
    """Create a checked private backup every seven days while supervisor is alive."""
    # Give the child bot time to create/migrate SQLite before its first snapshot.
    if STOP.wait(30):
        return
    while not STOP.is_set():
        try:
            from backup import create_weekly_backup_if_due
            path = create_weekly_backup_if_due(project_root=project)
            if path:
                print(f"Еженедельная резервная копия создана: {path}", flush=True)
        except Exception as exc:
            print(f"Не удалось создать еженедельную копию: {exc}", file=sys.stderr, flush=True)
        STOP.wait(6 * 60 * 60)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retry-delay", type=float, default=2.0, help="задержка перед первым перезапуском")
    parser.add_argument("--max-retry-delay", type=float, default=60.0, help="предел экспоненциальной задержки")
    parser.add_argument("--max-restarts", type=int, default=None, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if not acquire_supervisor_lock():
        return 0

    signal.signal(signal.SIGINT, _on_ctrl_c)
    for sig_name in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            signal.signal(sig, _keep_watchdog)

    project = Path(__file__).resolve().parent
    bot_file = project / "bot.py"
    if not bot_file.is_file():
        print(f"Не найден основной файл бота: {bot_file}", file=sys.stderr)
        return 2

    backup_thread = threading.Thread(
        target=_weekly_backup_worker, args=(project,),
        name="weekly-backup", daemon=True,
    )
    backup_thread.start()

    return supervise(
        [sys.executable, str(bot_file)],
        project,
        retry_delay=args.retry_delay,
        max_retry_delay=args.max_retry_delay,
        max_restarts=args.max_restarts,
    )


if __name__ == "__main__":
    raise SystemExit(main())
