#!/usr/bin/env python3
"""Private code + consistent SQLite backup helpers for Termux.

Secrets (.env), Git internals, caches, and virtual environments are never archived.
"""
from __future__ import annotations

import json
import os
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path.home() / ".env")
except Exception:
    pass

DEFAULT_DB = Path(os.path.expanduser(os.getenv("NEIGHBORS_BOT_DB", "~/neighbors_bot.db")))
DEFAULT_BACKUP_DIR = Path(os.path.expanduser(os.getenv("NEIBORHELP_BACKUP_DIR", "~/NeiborHelp_backups")))
EXCLUDED_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", "NeiborHelp_backups"}
EXCLUDED_FILES = {".env", "neighbors_bot.db", "bot.log"}


def sqlite_snapshot(source: Path, target: Path) -> None:
    """Create a transactionally consistent SQLite snapshot using SQLite's backup API."""
    if not source.is_file():
        raise FileNotFoundError(f"SQLite database not found: {source}")
    src = sqlite3.connect(str(source), timeout=30)
    dst = sqlite3.connect(str(target), timeout=30)
    try:
        src.backup(dst)
        result = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {result}")
    finally:
        dst.close()
        src.close()
    os.chmod(target, 0o600)


def _archive_project(project_root: Path, archive: tarfile.TarFile) -> list[str]:
    included = []
    for path in sorted(project_root.rglob("*")):
        relative = path.relative_to(project_root)
        if any(part in EXCLUDED_DIRS for part in relative.parts):
            continue
        secret_env = path.name.startswith(".env") and path.name != ".env.example"
        if (path.is_dir() or path.name in EXCLUDED_FILES or secret_env
                or path.name.endswith((".db", ".sqlite", ".sqlite3", ".pyc", ".log", ".pid"))):
            continue
        if path.is_file():
            archive.add(path, arcname=f"project/{relative}")
            included.append(str(relative))
    return included


def create_backup(
    project_root: Path | None = None,
    db_path: Path | None = None,
    backup_dir: Path | None = None,
    *,
    label: str = "weekly",
    keep: int = 8,
) -> Path:
    """Create a private gzip tar archive with source plus consistent DB; retain newest N."""
    project_root = (project_root or Path(__file__).resolve().parent).resolve()
    db_path = (db_path or DEFAULT_DB).expanduser().resolve()
    backup_dir = (backup_dir or DEFAULT_BACKUP_DIR).expanduser().resolve()
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(backup_dir, 0o700)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = backup_dir / f"{label}_{stamp}.tar.gz"
    fd, temp_name = tempfile.mkstemp(prefix=".backup_", suffix=".tar.gz", dir=backup_dir)
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with tarfile.open(temp_path, "w:gz") as archive:
            files = _archive_project(project_root, archive)
            database_included = db_path.is_file()
            if database_included:
                with tempfile.TemporaryDirectory(dir=backup_dir) as work:
                    db_copy = Path(work) / "neighbors_bot.db"
                    sqlite_snapshot(db_path, db_copy)
                    archive.add(db_copy, arcname="data/neighbors_bot.db")
            manifest = {
                "created_at": datetime.now(timezone.utc).isoformat(),
                "label": label,
                "project_root": str(project_root),
                "database_source": str(db_path),
                "database_included": database_included,
                "secrets_included": False,
                "project_files": files,
            }
            manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
            info = tarfile.TarInfo("MANIFEST.json")
            info.size = len(manifest_bytes)
            import io
            archive.addfile(info, io.BytesIO(manifest_bytes))
        os.chmod(temp_path, 0o600)
        temp_path.replace(target)
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise

    archives = sorted(backup_dir.glob("*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in archives[max(1, keep):]:
        old.unlink(missing_ok=True)
    return target


def create_weekly_backup_if_due(
    project_root: Path | None = None,
    db_path: Path | None = None,
    backup_dir: Path | None = None,
    *,
    interval_days: int = 7,
) -> Path | None:
    backup_dir = (backup_dir or DEFAULT_BACKUP_DIR).expanduser().resolve()
    existing = sorted(backup_dir.glob("weekly_*.tar.gz"), key=lambda p: p.stat().st_mtime, reverse=True) if backup_dir.exists() else []
    if existing:
        last = datetime.fromtimestamp(existing[0].stat().st_mtime, tz=timezone.utc)
        if datetime.now(timezone.utc) - last < timedelta(days=interval_days):
            return None
    return create_backup(project_root, db_path, backup_dir, label="weekly")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--weekly-check", action="store_true", help="Create a backup only if one is due")
    parser.add_argument("--label", default="manual", help="Backup filename label")
    parser.add_argument("--project-root", type=Path, default=None)
    parser.add_argument("--db-path", type=Path, default=None)
    parser.add_argument("--backup-dir", type=Path, default=None)
    args = parser.parse_args()
    if args.weekly_check:
        result = create_weekly_backup_if_due(args.project_root, args.db_path, args.backup_dir)
    else:
        result = create_backup(args.project_root, args.db_path, args.backup_dir, label=args.label)
    print(f"Backup created: {result}" if result else "Weekly backup is not due yet.")
