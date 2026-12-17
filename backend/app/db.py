"""SQLite access. Writes are serialized with one process-wide lock.

Do not open a second connection while one is already held; the lock is not
re-entrant. Callers do their SQL inside a single `connect()` block.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

from app.config import get_settings

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS screens (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    tv_ip TEXT,
    mac TEXT,
    adb_port INTEGER NOT NULL DEFAULT 5555,
    wol_enabled INTEGER NOT NULL DEFAULT 1,
    adb_sleep_enabled INTEGER NOT NULL DEFAULT 1,
    adb_wake_enabled INTEGER NOT NULL DEFAULT 1,
    blackout_enabled INTEGER NOT NULL DEFAULT 1,
    notes TEXT,
    override_mode TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS heartbeats (
    screen_id TEXT PRIMARY KEY REFERENCES screens(id) ON DELETE CASCADE,
    reported_at TEXT NOT NULL,
    app_version TEXT,
    ip TEXT,
    mode TEXT,
    current_item_id TEXT,
    current_media_name TEXT,
    cache_count INTEGER,
    cache_bytes INTEGER,
    free_bytes INTEGER,
    device_admin INTEGER,
    revision TEXT,
    message TEXT
);

CREATE TABLE IF NOT EXISTS power_schedules (
    screen_id TEXT NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    weekday INTEGER NOT NULL,
    on_time TEXT,
    off_time TEXT,
    enabled INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (screen_id, weekday)
);

CREATE TABLE IF NOT EXISTS power_events (
    screen_id TEXT NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    slot_key TEXT NOT NULL,
    fired_at TEXT NOT NULL,
    PRIMARY KEY (screen_id, slot_key)
);

CREATE TABLE IF NOT EXISTS power_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    screen_id TEXT,
    action TEXT NOT NULL,
    method TEXT NOT NULL,
    success INTEGER NOT NULL,
    message TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS diagnostics (
    screen_id TEXT NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    method TEXT NOT NULL,
    status TEXT NOT NULL,
    detail TEXT,
    tested_at TEXT,
    PRIMARY KEY (screen_id, method)
);

CREATE TABLE IF NOT EXISTS media (
    id TEXT PRIMARY KEY,
    original_name TEXT NOT NULL,
    ext TEXT NOT NULL,
    mime TEXT NOT NULL,
    kind TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    width INTEGER,
    height INTEGER,
    duration_ms INTEGER,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS playlists (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    exclusive INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 0,
    start_date TEXT,
    end_date TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS playlist_screens (
    playlist_id TEXT NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    screen_id TEXT NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    PRIMARY KEY (playlist_id, screen_id)
);

CREATE TABLE IF NOT EXISTS playlist_items (
    id TEXT PRIMARY KEY,
    playlist_id TEXT NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    media_id TEXT NOT NULL REFERENCES media(id),
    sort_order INTEGER NOT NULL,
    duration_sec INTEGER,
    start_date TEXT,
    end_date TEXT,
    window_start TEXT,
    window_end TEXT,
    weekdays TEXT NOT NULL DEFAULT '0,1,2,3,4,5,6',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS commands (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    screen_id TEXT NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
    type TEXT NOT NULL,
    created_at TEXT NOT NULL,
    consumed_at TEXT
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS login_failures (
    source BLOB NOT NULL,
    failed_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_items_playlist ON playlist_items(playlist_id, sort_order);
CREATE INDEX IF NOT EXISTS idx_logs_created ON power_logs(id DESC);
CREATE INDEX IF NOT EXISTS idx_commands_open ON commands(screen_id, consumed_at);
"""


def now_iso() -> str:
    return datetime.now(get_settings().tz).isoformat(timespec="seconds")


def init_db() -> None:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.media_dir.mkdir(parents=True, exist_ok=True)
    (settings.media_dir / "thumbs").mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with _lock:
        conn = sqlite3.connect(settings.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def one(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> dict | None:
    row = conn.execute(sql, args).fetchone()
    return dict(row) if row else None


def all_rows(conn: sqlite3.Connection, sql: str, args: tuple = ()) -> list[dict]:
    return [dict(row) for row in conn.execute(sql, args).fetchall()]
