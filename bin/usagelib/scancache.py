"""A SQLite cache of transcript records, keyed by path, size and mtime."""
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from .warn import warn


def fingerprint(*source_files):
    """A digest of the code that produces the records, so editing it invalidates them."""
    digest = hashlib.sha256()
    for source in source_files:
        digest.update(Path(source).read_bytes())
    return digest.hexdigest()


def load(db_path, current_fingerprint):
    """Return {path: (size, mtime_ns, record)}; empty when the cache is missing, stale or unreadable."""
    if not db_path.is_file():
        return {}
    try:
        with closing(sqlite3.connect(f"file:{quote(str(db_path))}?mode=ro", uri=True)) as db:
            if db.execute("SELECT value FROM meta WHERE key = 'fingerprint'").fetchone() != (current_fingerprint,):
                return {}
            rows = db.execute("SELECT path, size, mtime_ns, record FROM transcripts")
            return {path: (size, mtime_ns, json.loads(record)) for path, size, mtime_ns, record in rows}
    except (sqlite3.Error, json.JSONDecodeError) as e:
        warn(f"scan cache {db_path} is unreadable: {e}; every transcript is re-read")
        return {}


def _restrict(db_path):
    """Records hold session titles and working directories, so the file is owner-only like the transcripts."""
    fd = os.open(db_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)


def _write(db_path, current_fingerprint, changed, live_paths):
    _restrict(db_path)
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS transcripts (path TEXT PRIMARY KEY, size INTEGER, mtime_ns INTEGER, record TEXT)")
        if db.execute("SELECT value FROM meta WHERE key = 'fingerprint'").fetchone() != (current_fingerprint,):
            db.execute("DELETE FROM transcripts")
            db.execute("INSERT OR REPLACE INTO meta VALUES ('fingerprint', ?)", (current_fingerprint,))
        db.executemany(
            "INSERT OR REPLACE INTO transcripts VALUES (?, ?, ?, ?)",
            ((path, size, mtime_ns, json.dumps(record)) for path, (size, mtime_ns, record) in changed.items()),
        )
        stale = [(path,) for (path,) in db.execute("SELECT path FROM transcripts") if path not in live_paths]
        db.executemany("DELETE FROM transcripts WHERE path = ?", stale)


def _note(db_path, error):
    warn(f"cannot update scan cache {db_path}: {error}")


def _rebuild(db_path, current_fingerprint, changed, live_paths):
    try:
        db_path.unlink(missing_ok=True)
        _write(db_path, current_fingerprint, changed, live_paths)
    except (sqlite3.Error, OSError) as e:
        _note(db_path, e)


def store(db_path, current_fingerprint, changed, live_paths):
    """Upsert the changed records and drop paths no longer live. The parent directory is never created."""
    try:
        _write(db_path, current_fingerprint, changed, live_paths)
    except (sqlite3.OperationalError, OSError) as e:
        _note(db_path, e)
    except sqlite3.DatabaseError:
        _rebuild(db_path, current_fingerprint, changed, live_paths)
