"""Verified daily copy of office.db, taken on a request when the newest copy is over 24 hours old."""
import glob
import os
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

from app import db

KEEP = 7
RETRY_SECONDS = 900
_lock = threading.Lock()
_last_attempt = 0.0


def _dir() -> Path:
    return Path(os.getenv("BACKUP_DIR") or (Path.home() / "backups"))


def _max_age() -> float:
    return float(os.getenv("BACKUP_MAX_AGE_HOURS", "24")) * 3600


def _healthy(path) -> bool:
    c = sqlite3.connect(str(path))
    try:
        res = c.execute("PRAGMA integrity_check").fetchall()
        n = c.execute("SELECT COUNT(*) FROM agents").fetchone()[0]
        return res == [("ok",)] and n > 0
    finally:
        c.close()


def _copies():
    return sorted(glob.glob(str(_dir() / "office-*.db")))


def newest_age():
    files = _copies()
    return time.time() - os.path.getmtime(files[-1]) if files else None


def run_backup() -> str:
    """Copy office.db with the sqlite backup API. Only a copy that passes the check counts."""
    d = _dir()
    d.mkdir(parents=True, exist_ok=True)
    if not _healthy(db.DB_PATH):
        raise RuntimeError("source database failed its check, no backup made")
    final = d / ("office-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".db")
    tmp = Path(str(final) + ".tmp")
    if tmp.exists():
        tmp.unlink()
    src = sqlite3.connect(str(db.DB_PATH))
    dst = sqlite3.connect(str(tmp))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    if not _healthy(tmp):
        tmp.unlink()
        raise RuntimeError("copy failed its check, discarded")
    os.replace(tmp, final)
    for old in _copies()[:-KEEP]:
        os.remove(old)
    return str(final)


def maybe_backup() -> None:
    """Cheap when nothing is due. Never raises, never retries more than every 15 minutes."""
    global _last_attempt
    try:
        age = newest_age()
        if age is not None and age < _max_age():
            return
        if not _lock.acquire(blocking=False):
            return
        try:
            if time.time() - _last_attempt < RETRY_SECONDS:
                return
            _last_attempt = time.time()
            print("backup:", run_backup(), flush=True)
        finally:
            _lock.release()
    except Exception as exc:
        print("backup failed:", exc, flush=True)
