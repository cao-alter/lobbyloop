"""SQL for screens, playlists, media records, sessions, and power logs."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from app.db import all_rows, connect, init_db, now_iso, one

ITEMS_SQL = """
SELECT i.id, i.playlist_id, i.media_id, i.sort_order, i.duration_sec,
       i.start_date, i.end_date, i.window_start, i.window_end, i.weekdays,
       m.original_name, m.kind, m.mime, m.ext, m.size_bytes, m.width, m.height,
       m.duration_ms, m.sha256,
       p.name AS playlist_name, p.priority, p.exclusive,
       p.start_date AS playlist_start, p.end_date AS playlist_end,
       p.enabled AS playlist_enabled
FROM playlist_items i
JOIN playlists p ON p.id = i.playlist_id
JOIN playlist_screens ps ON ps.playlist_id = p.id
JOIN media m ON m.id = i.media_id
WHERE ps.screen_id = ?
  AND p.enabled = 1
ORDER BY p.priority DESC, p.created_at ASC, i.sort_order ASC, i.id ASC
"""


def seed_if_empty() -> None:
    with connect() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM screens").fetchone()["c"]
        if count:
            return
        stamp = now_iso()
        conn.execute(
            """INSERT INTO screens
               (id, name, adb_port, wol_enabled, adb_sleep_enabled, adb_wake_enabled,
                blackout_enabled, created_at, updated_at)
               VALUES ('main', '默认屏幕', 5555, 1, 1, 1, 1, ?, ?)""",
            (stamp, stamp),
        )


def list_screens() -> list[dict]:
    with connect() as conn:
        return all_rows(conn, "SELECT * FROM screens ORDER BY created_at, id")


def get_screen(screen_id: str) -> dict | None:
    with connect() as conn:
        return one(conn, "SELECT * FROM screens WHERE id = ?", (screen_id,))


def create_screen(screen_id: str, name: str) -> dict:
    stamp = now_iso()
    with connect() as conn:
        if one(conn, "SELECT id FROM screens WHERE id = ?", (screen_id,)):
            raise ValueError("这个编号已经存在")
        conn.execute(
            """INSERT INTO screens
               (id, name, adb_port, wol_enabled, adb_sleep_enabled, adb_wake_enabled,
                blackout_enabled, created_at, updated_at)
               VALUES (?, ?, 5555, 1, 1, 1, 1, ?, ?)""",
            (screen_id, name, stamp, stamp),
        )
    screen = get_screen(screen_id)
    assert screen is not None
    return screen


def update_screen(screen_id: str, fields: dict) -> dict:
    current = get_screen(screen_id)
    if current is None:
        raise ValueError("找不到这块屏幕")
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            """UPDATE screens SET name=?, tv_ip=?, mac=?, adb_port=?,
                   wol_enabled=?, adb_sleep_enabled=?, adb_wake_enabled=?,
                   blackout_enabled=?, notes=?, updated_at=?
               WHERE id=?""",
            (
                fields["name"],
                fields.get("tv_ip"),
                fields.get("mac"),
                fields["adb_port"],
                1 if fields["wol_enabled"] else 0,
                1 if fields["adb_sleep_enabled"] else 0,
                1 if fields["adb_wake_enabled"] else 0,
                1 if fields["blackout_enabled"] else 0,
                fields.get("notes") or "",
                stamp,
                screen_id,
            ),
        )
    screen = get_screen(screen_id)
    assert screen is not None
    return screen


def delete_screen(screen_id: str) -> None:
    with connect() as conn:
        if not one(conn, "SELECT id FROM screens WHERE id = ?", (screen_id,)):
            raise ValueError("找不到这块屏幕")
        conn.execute("DELETE FROM screens WHERE id = ?", (screen_id,))


def list_schedules(screen_id: str) -> list[dict]:
    with connect() as conn:
        return all_rows(
            conn,
            "SELECT weekday, on_time, off_time, enabled FROM power_schedules WHERE screen_id = ? ORDER BY weekday",
            (screen_id,),
        )


def replace_schedules(screen_id: str, days: list[dict]) -> list[dict]:
    if get_screen(screen_id) is None:
        raise ValueError("找不到这块屏幕")
    with connect() as conn:
        conn.execute("DELETE FROM power_schedules WHERE screen_id = ?", (screen_id,))
        for day in days:
            conn.execute(
                """INSERT INTO power_schedules (screen_id, weekday, on_time, off_time, enabled)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    screen_id,
                    day["weekday"],
                    day.get("on_time"),
                    day.get("off_time"),
                    1 if day.get("enabled") else 0,
                ),
            )
    return list_schedules(screen_id)


def set_override(screen_id: str, mode: str | None) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE screens SET override_mode = ?, updated_at = ? WHERE id = ?",
            (mode, now_iso(), screen_id),
        )


def clear_override(screen_id: str) -> None:
    set_override(screen_id, None)


def fired_slots(screen_id: str) -> set[str]:
    with connect() as conn:
        rows = all_rows(conn, "SELECT slot_key FROM power_events WHERE screen_id = ?", (screen_id,))
    return {row["slot_key"] for row in rows}


def mark_fired(screen_id: str, slot_key: str) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT INTO power_events (screen_id, slot_key, fired_at) VALUES (?, ?, ?)
               ON CONFLICT(screen_id, slot_key) DO NOTHING""",
            (screen_id, slot_key, now_iso()),
        )


def add_log(screen_id: str | None, action: str, method: str, success: bool, message: str) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT INTO power_logs (screen_id, action, method, success, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (screen_id, action, method, 1 if success else 0, (message or "")[:1000], now_iso()),
        )


def list_logs(screen_id: str | None = None, limit: int = 30) -> list[dict]:
    with connect() as conn:
        if screen_id:
            return all_rows(
                conn,
                """SELECT l.*, s.name AS screen_name
                   FROM power_logs l LEFT JOIN screens s ON s.id = l.screen_id
                   WHERE l.screen_id = ? ORDER BY l.id DESC LIMIT ?""",
                (screen_id, limit),
            )
        return all_rows(
            conn,
            """SELECT l.*, s.name AS screen_name
               FROM power_logs l LEFT JOIN screens s ON s.id = l.screen_id
               ORDER BY l.id DESC LIMIT ?""",
            (limit,),
        )


def set_diag(screen_id: str, method: str, status: str, detail: str) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT INTO diagnostics (screen_id, method, status, detail, tested_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(screen_id, method) DO UPDATE SET
                 status = excluded.status,
                 detail = excluded.detail,
                 tested_at = excluded.tested_at""",
            (screen_id, method, status, (detail or "")[:1000], now_iso()),
        )


def list_diagnostics(screen_id: str) -> list[dict]:
    with connect() as conn:
        return all_rows(
            conn,
            "SELECT method, status, detail, tested_at FROM diagnostics WHERE screen_id = ?",
            (screen_id,),
        )


def enqueue_command(screen_id: str, command_type: str) -> int:
    with connect() as conn:
        cursor = conn.execute(
            "INSERT INTO commands (screen_id, type, created_at) VALUES (?, ?, ?)",
            (screen_id, command_type, now_iso()),
        )
        return int(cursor.lastrowid)


def ack_commands(screen_id: str, command_ids: list[int]) -> None:
    if not command_ids:
        return
    stamp = now_iso()
    with connect() as conn:
        for command_id in command_ids:
            conn.execute(
                """UPDATE commands SET consumed_at = ?
                   WHERE id = ? AND screen_id = ? AND consumed_at IS NULL""",
                (stamp, int(command_id), screen_id),
            )


def upsert_heartbeat(screen_id: str, fields: dict) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT INTO heartbeats (
                   screen_id, reported_at, app_version, ip, mode, current_item_id,
                   current_media_name, cache_count, cache_bytes, free_bytes,
                   device_admin, revision, message
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(screen_id) DO UPDATE SET
                 reported_at = excluded.reported_at,
                 app_version = excluded.app_version,
                 ip = excluded.ip,
                 mode = excluded.mode,
                 current_item_id = excluded.current_item_id,
                 current_media_name = excluded.current_media_name,
                 cache_count = excluded.cache_count,
                 cache_bytes = excluded.cache_bytes,
                 free_bytes = excluded.free_bytes,
                 device_admin = excluded.device_admin,
                 revision = excluded.revision,
                 message = excluded.message""",
            (
                screen_id,
                now_iso(),
                fields.get("app_version"),
                fields.get("ip"),
                fields.get("mode"),
                fields.get("current_item_id"),
                fields.get("current_media_name"),
                fields.get("cache_count"),
                fields.get("cache_bytes"),
                fields.get("free_bytes"),
                1 if fields.get("device_admin") else 0,
                fields.get("revision"),
                (fields.get("message") or "")[:500],
            ),
        )


def get_heartbeat(screen_id: str) -> dict | None:
    with connect() as conn:
        return one(conn, "SELECT * FROM heartbeats WHERE screen_id = ?", (screen_id,))


def list_heartbeats() -> dict[str, dict]:
    with connect() as conn:
        rows = all_rows(conn, "SELECT * FROM heartbeats")
    return {row["screen_id"]: row for row in rows}


def load_playback(screen_id: str) -> dict | None:
    with connect() as conn:
        screen = one(conn, "SELECT * FROM screens WHERE id = ?", (screen_id,))
        if screen is None:
            return None
        schedules = all_rows(
            conn,
            "SELECT weekday, on_time, off_time, enabled FROM power_schedules WHERE screen_id = ? ORDER BY weekday",
            (screen_id,),
        )
        items = all_rows(conn, ITEMS_SQL, (screen_id,))
        commands = all_rows(
            conn,
            """SELECT id, type, created_at FROM commands
               WHERE screen_id = ? AND consumed_at IS NULL ORDER BY id LIMIT 20""",
            (screen_id,),
        )
        return {"screen": screen, "schedules": schedules, "items": items, "commands": commands}


def load_preview(screen_id: str) -> dict | None:
    with connect() as conn:
        screen = one(conn, "SELECT * FROM screens WHERE id = ?", (screen_id,))
        if screen is None:
            return None
        schedules = all_rows(
            conn,
            "SELECT weekday, on_time, off_time, enabled FROM power_schedules WHERE screen_id = ? ORDER BY weekday",
            (screen_id,),
        )
        items = all_rows(conn, ITEMS_SQL, (screen_id,))
        return {"screen": screen, "schedules": schedules, "items": items}


def insert_media(record: dict) -> dict:
    with connect() as conn:
        conn.execute(
            """INSERT INTO media
               (id, original_name, ext, mime, kind, size_bytes, width, height, duration_ms, sha256, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                record["id"],
                record["original_name"],
                record["ext"],
                record["mime"],
                record["kind"],
                record["size_bytes"],
                record.get("width"),
                record.get("height"),
                record.get("duration_ms"),
                record["sha256"],
                now_iso(),
            ),
        )
        return one(conn, "SELECT * FROM media WHERE id = ?", (record["id"],))  # type: ignore[return-value]


def list_media() -> list[dict]:
    with connect() as conn:
        return all_rows(conn, "SELECT * FROM media ORDER BY created_at DESC, id DESC")


def get_media(media_id: str) -> dict | None:
    with connect() as conn:
        return one(conn, "SELECT * FROM media WHERE id = ?", (media_id,))


def delete_media(media_id: str) -> dict:
    with connect() as conn:
        media = one(conn, "SELECT * FROM media WHERE id = ?", (media_id,))
        if media is None:
            raise ValueError("找不到这个素材")
        used = conn.execute(
            "SELECT COUNT(*) AS c FROM playlist_items WHERE media_id = ?",
            (media_id,),
        ).fetchone()["c"]
        if used:
            raise ValueError("这个素材还在排期里，请先从排期中移除")
        conn.execute("DELETE FROM media WHERE id = ?", (media_id,))
        return media


def list_playlists() -> list[dict]:
    with connect() as conn:
        playlists = all_rows(conn, "SELECT * FROM playlists ORDER BY priority DESC, created_at ASC")
        links = all_rows(conn, "SELECT playlist_id, screen_id FROM playlist_screens")
        counts = all_rows(
            conn,
            "SELECT playlist_id, COUNT(*) AS c FROM playlist_items GROUP BY playlist_id",
        )
    screens: dict[str, list[str]] = {}
    for link in links:
        screens.setdefault(link["playlist_id"], []).append(link["screen_id"])
    item_counts = {row["playlist_id"]: row["c"] for row in counts}
    for playlist in playlists:
        playlist["screen_ids"] = screens.get(playlist["id"], [])
        playlist["item_count"] = item_counts.get(playlist["id"], 0)
    return playlists


def get_playlist(playlist_id: str) -> dict | None:
    with connect() as conn:
        playlist = one(conn, "SELECT * FROM playlists WHERE id = ?", (playlist_id,))
        if playlist is None:
            return None
        links = all_rows(
            conn,
            "SELECT screen_id FROM playlist_screens WHERE playlist_id = ? ORDER BY screen_id",
            (playlist_id,),
        )
        items = all_rows(
            conn,
            """SELECT i.*, m.original_name, m.kind, m.ext, m.size_bytes, m.duration_ms, m.width, m.height
               FROM playlist_items i JOIN media m ON m.id = i.media_id
               WHERE i.playlist_id = ?
               ORDER BY i.sort_order ASC, i.id ASC""",
            (playlist_id,),
        )
    playlist["screen_ids"] = [row["screen_id"] for row in links]
    playlist["items"] = items
    return playlist


def create_playlist(name: str) -> dict:
    playlist_id = secrets.token_hex(6)
    stamp = now_iso()
    with connect() as conn:
        conn.execute(
            """INSERT INTO playlists
               (id, name, enabled, exclusive, priority, created_at, updated_at)
               VALUES (?, ?, 1, 0, 0, ?, ?)""",
            (playlist_id, name, stamp, stamp),
        )
    playlist = get_playlist(playlist_id)
    assert playlist is not None
    return playlist


def update_playlist(playlist_id: str, fields: dict, screen_ids: list[str]) -> dict:
    if get_playlist(playlist_id) is None:
        raise ValueError("找不到这个排期")
    with connect() as conn:
        known = {row["id"] for row in all_rows(conn, "SELECT id FROM screens")}
        unknown = [screen_id for screen_id in screen_ids if screen_id not in known]
        if unknown:
            raise ValueError("有屏幕编号不存在：" + "、".join(unknown))
        conn.execute(
            """UPDATE playlists
               SET name=?, enabled=?, exclusive=?, priority=?, start_date=?, end_date=?, updated_at=?
               WHERE id=?""",
            (
                fields["name"],
                1 if fields["enabled"] else 0,
                1 if fields["exclusive"] else 0,
                fields["priority"],
                fields.get("start_date"),
                fields.get("end_date"),
                now_iso(),
                playlist_id,
            ),
        )
        conn.execute("DELETE FROM playlist_screens WHERE playlist_id = ?", (playlist_id,))
        for screen_id in screen_ids:
            conn.execute(
                "INSERT INTO playlist_screens (playlist_id, screen_id) VALUES (?, ?)",
                (playlist_id, screen_id),
            )
    playlist = get_playlist(playlist_id)
    assert playlist is not None
    return playlist


def delete_playlist(playlist_id: str) -> None:
    with connect() as conn:
        if not one(conn, "SELECT id FROM playlists WHERE id = ?", (playlist_id,)):
            raise ValueError("找不到这个排期")
        conn.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))


def _duplicate_name(source_name: str, custom_name: str | None) -> str:
    if custom_name is not None:
        if not isinstance(custom_name, str):
            raise ValueError("排期名称格式不正确")
        cleaned = custom_name.strip()
        if cleaned:
            if len(cleaned) > 80:
                raise ValueError("排期名称请控制在 80 字以内")
            return cleaned
    suffix = " 副本"
    base = (source_name or "").strip()
    prefix = base[: 80 - len(suffix)].rstrip()
    return f"{prefix}{suffix}" if prefix else "副本"


def duplicate_playlist(playlist_id: str, name: str | None = None) -> dict:
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        source = one(conn, "SELECT * FROM playlists WHERE id = ?", (playlist_id,))
        if source is None:
            raise ValueError("找不到这个排期")
        target_name = _duplicate_name(source["name"], name)
        items = all_rows(
            conn,
            """SELECT media_id, duration_sec, start_date, end_date,
                      window_start, window_end, weekdays
               FROM playlist_items
               WHERE playlist_id = ?
               ORDER BY sort_order ASC, id ASC""",
            (playlist_id,),
        )
        new_id = secrets.token_hex(6)
        stamp = now_iso()
        conn.execute(
            """INSERT INTO playlists
               (id, name, enabled, exclusive, priority, start_date, end_date, created_at, updated_at)
               VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?)""",
            (
                new_id,
                target_name,
                1 if source.get("exclusive") else 0,
                source.get("priority") or 0,
                source.get("start_date"),
                source.get("end_date"),
                stamp,
                stamp,
            ),
        )
        if items:
            conn.executemany(
                """INSERT INTO playlist_items
                   (id, playlist_id, media_id, sort_order, duration_sec, start_date, end_date,
                    window_start, window_end, weekdays, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    (
                        secrets.token_hex(6),
                        new_id,
                        item["media_id"],
                        index,
                        item["duration_sec"],
                        item["start_date"],
                        item["end_date"],
                        item["window_start"],
                        item["window_end"],
                        item["weekdays"] or "0,1,2,3,4,5,6",
                        stamp,
                    )
                    for index, item in enumerate(items)
                ),
            )
    playlist = get_playlist(new_id)
    assert playlist is not None
    return playlist


def add_item(playlist_id: str, media_id: str, fields: dict) -> dict:
    with connect() as conn:
        if not one(conn, "SELECT id FROM playlists WHERE id = ?", (playlist_id,)):
            raise ValueError("找不到这个排期")
        if not one(conn, "SELECT id FROM media WHERE id = ?", (media_id,)):
            raise ValueError("找不到这个素材")
        current = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS m FROM playlist_items WHERE playlist_id = ?",
            (playlist_id,),
        ).fetchone()["m"]
        item_id = secrets.token_hex(6)
        conn.execute(
            """INSERT INTO playlist_items
               (id, playlist_id, media_id, sort_order, duration_sec, start_date, end_date,
                window_start, window_end, weekdays, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                item_id,
                playlist_id,
                media_id,
                int(current) + 1,
                fields.get("duration_sec"),
                fields.get("start_date"),
                fields.get("end_date"),
                fields.get("window_start"),
                fields.get("window_end"),
                fields.get("weekdays") or "0,1,2,3,4,5,6",
                now_iso(),
            ),
        )
    playlist = get_playlist(playlist_id)
    assert playlist is not None
    return next(item for item in playlist["items"] if item["id"] == item_id)


def add_items(playlist_id: str, media_ids: list[str]) -> dict:
    if not isinstance(media_ids, list) or not media_ids:
        raise ValueError("请至少选择一个素材")
    if not all(isinstance(media_id, str) and media_id.strip() for media_id in media_ids):
        raise ValueError("素材列表格式不正确")
    if len(set(media_ids)) != len(media_ids):
        raise ValueError("同一次批量加入不能包含重复素材")
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not one(conn, "SELECT id FROM playlists WHERE id = ?", (playlist_id,)):
            raise ValueError("找不到这个排期")
        existing_media: set[str] = set()
        for start in range(0, len(media_ids), 500):
            chunk = media_ids[start : start + 500]
            placeholders = ",".join("?" for _ in chunk)
            rows = all_rows(
                conn,
                f"SELECT id FROM media WHERE id IN ({placeholders})",
                tuple(chunk),
            )
            existing_media.update(row["id"] for row in rows)
        if len(existing_media) != len(media_ids):
            raise ValueError("部分素材已失效，未加入任何内容。请刷新素材库后重试")
        current = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS m FROM playlist_items WHERE playlist_id = ?",
            (playlist_id,),
        ).fetchone()["m"]
        base_order = int(current) + 1
        stamp = now_iso()
        conn.executemany(
            """INSERT INTO playlist_items
               (id, playlist_id, media_id, sort_order, weekdays, created_at)
               VALUES (?, ?, ?, ?, '0,1,2,3,4,5,6', ?)""",
            ((secrets.token_hex(6), playlist_id, media_id, base_order + offset, stamp)
             for offset, media_id in enumerate(media_ids)),
        )
    playlist = get_playlist(playlist_id)
    if playlist is None:
        raise ValueError("找不到这个排期")
    return playlist


def update_item(item_id: str, fields: dict) -> dict:
    with connect() as conn:
        row = one(conn, "SELECT playlist_id FROM playlist_items WHERE id = ?", (item_id,))
        if row is None:
            raise ValueError("找不到这条内容")
        conn.execute(
            """UPDATE playlist_items
               SET duration_sec=?, start_date=?, end_date=?, window_start=?, window_end=?, weekdays=?
               WHERE id=?""",
            (
                fields.get("duration_sec"),
                fields.get("start_date"),
                fields.get("end_date"),
                fields.get("window_start"),
                fields.get("window_end"),
                fields.get("weekdays") or "0,1,2,3,4,5,6",
                item_id,
            ),
        )
        playlist_id = row["playlist_id"]
    playlist = get_playlist(playlist_id)
    assert playlist is not None
    return next(item for item in playlist["items"] if item["id"] == item_id)


def delete_item(item_id: str) -> None:
    with connect() as conn:
        if not one(conn, "SELECT id FROM playlist_items WHERE id = ?", (item_id,)):
            raise ValueError("找不到这条内容")
        conn.execute("DELETE FROM playlist_items WHERE id = ?", (item_id,))


def set_image_duration(playlist_id: str, item_ids: list[str], seconds: int) -> None:
    """Only change the images the editor showed when the user applied the batch."""
    with connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        images = all_rows(
            conn,
            """SELECT i.id FROM playlist_items i JOIN media m ON m.id = i.media_id
               WHERE i.playlist_id = ? AND m.kind = 'image'""",
            (playlist_id,),
        )
        if not images or sorted(item_ids) != sorted(row["id"] for row in images):
            raise ValueError("排期中的图片已变化，请刷新后重试")
        conn.execute(
            """UPDATE playlist_items SET duration_sec = ?
               WHERE playlist_id = ? AND media_id IN (SELECT id FROM media WHERE kind = 'image')""",
            (seconds, playlist_id),
        )


def reorder_items(playlist_id: str, ordered_ids: list[str]) -> None:
    with connect() as conn:
        rows = all_rows(
            conn,
            "SELECT id FROM playlist_items WHERE playlist_id = ? ORDER BY sort_order, id",
            (playlist_id,),
        )
        existing = [row["id"] for row in rows]
        if sorted(existing) != sorted(ordered_ids) or len(existing) != len(set(ordered_ids)):
            raise ValueError("排序列表和排期里的内容不一致")
        for index, item_id in enumerate(ordered_ids):
            conn.execute(
                "UPDATE playlist_items SET sort_order = ? WHERE id = ? AND playlist_id = ?",
                (index, item_id, playlist_id),
            )


def create_session(session_key: str, days: int) -> None:
    created = datetime.now(timezone.utc)
    expires = created + timedelta(days=days)
    with connect() as conn:
        conn.execute(
            "DELETE FROM sessions WHERE expires_at <= ? OR token NOT LIKE 'v2:%'",
            (created.isoformat(timespec="seconds"),),
        )
        conn.execute(
            "INSERT INTO sessions (token, created_at, expires_at) VALUES (?, ?, ?)",
            (session_key, created.isoformat(timespec="seconds"), expires.isoformat(timespec="seconds")),
        )


def session_valid(token: str) -> bool:
    if not token:
        return False
    with connect() as conn:
        row = one(conn, "SELECT expires_at FROM sessions WHERE token = ?", (token,))
        if row is None:
            return False
        try:
            expires = datetime.fromisoformat(row["expires_at"])
        except ValueError:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            return False
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires < datetime.now(timezone.utc):
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            return False
    return True


def delete_session(token: str) -> None:
    if not token:
        return
    with connect() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def counts() -> dict:
    with connect() as conn:
        media_count = conn.execute("SELECT COUNT(*) AS c FROM media").fetchone()["c"]
        playlist_count = conn.execute("SELECT COUNT(*) AS c FROM playlists").fetchone()["c"]
    return {"media_count": media_count, "playlist_count": playlist_count}
