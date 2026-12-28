"""Build the JSON document the TV polls. Revision ignores clock and one-shot commands."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta

from app.config import get_settings
from app.db import now_iso
from app.repo import load_playback, load_preview

from app.schedule import (
    ItemRule,
    date_in_range,
    iso_weekday,
    item_active,
    item_in_prefetch,
    next_power_event,
    parse_date,
    parse_hhmm,
    parse_weekdays,
    power_should_play,
    resolve_power_mode,
)

_PREVIEW_AT = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}\Z")


def _filled_schedules(rows: list[dict]) -> list[dict]:
    by_day = {int(row["weekday"]): row for row in rows}
    filled = []
    for weekday in range(7):
        row = by_day.get(weekday)
        if row is None:
            filled.append({"weekday": weekday, "enabled": False, "on_time": "", "off_time": ""})
        else:
            filled.append(
                {
                    "weekday": weekday,
                    "enabled": bool(row.get("enabled")),
                    "on_time": row.get("on_time") or "",
                    "off_time": row.get("off_time") or "",
                }
            )
    return filled


def power_view(screen: dict, schedules: list[dict], now: datetime) -> dict:
    today = next((row for row in schedules if int(row["weekday"]) == iso_weekday(now)), None)
    if today is None:
        should_play = True
    else:
        should_play = power_should_play(
            bool(today.get("enabled")),
            parse_hhmm(today.get("on_time")),
            parse_hhmm(today.get("off_time")),
            now.time(),
        )
    mode, source = resolve_power_mode(
        override_mode=screen.get("override_mode"),
        blackout_enabled=bool(screen.get("blackout_enabled")),
        should_play=should_play,
    )
    return {
        "mode": mode,
        "source": source,
        "schedule_playing": should_play,
        "blackout_enabled": bool(screen.get("blackout_enabled")),
        "schedule": _filled_schedules(schedules),
    }


def _rules_for(row: dict) -> tuple[ItemRule, ItemRule]:
    """Playlist date range and item rule. Item weekdays/window live on the item rule."""
    playlist_rule = ItemRule(
        start_date=parse_date(row.get("playlist_start")),
        end_date=parse_date(row.get("playlist_end")),
        window_start=None,
        window_end=None,
        weekdays=tuple(range(7)),
    )
    item_rule = ItemRule(
        start_date=parse_date(row.get("start_date")),
        end_date=parse_date(row.get("end_date")),
        window_start=parse_hhmm(row.get("window_start")),
        window_end=parse_hhmm(row.get("window_end")),
        weekdays=parse_weekdays(row.get("weekdays")),
    )
    return playlist_rule, item_rule


def parse_preview_at(value: str | None, tz=None) -> tuple[datetime, str]:
    if not isinstance(value, str) or not _PREVIEW_AT.match(value):
        raise ValueError("预览时间格式应为 YYYY-MM-DDTHH:MM")
    zone = tz if tz is not None else get_settings().tz
    try:
        moment = datetime(
            int(value[0:4]),
            int(value[5:7]),
            int(value[8:10]),
            int(value[11:13]),
            int(value[14:16]),
            tzinfo=zone,
        )
    except ValueError as exc:
        raise ValueError("预览日期或时间无效") from exc
    return moment, value


def _in_prefetch(rule: ItemRule, today: date, prefetch_days: int) -> bool:
    if prefetch_days > 0 and today > date.max - timedelta(days=prefetch_days):
        return not (rule.end_date and rule.end_date < today)
    return item_in_prefetch(rule, today, prefetch_days)


def _evaluate_items(
    rows: list[dict],
    moment: datetime,
    *,
    include_prefetch: bool,
    prefetch_days: int = 0,
) -> tuple[list[tuple[dict, bool, bool]], bool, bool]:
    today = moment.date()
    candidates: list[tuple[dict, bool]] = []
    exclusive_playlists: set[str] = set()
    for row in rows:
        playlist_rule, item_rule = _rules_for(row)
        if include_prefetch:
            if not _in_prefetch(playlist_rule, today, prefetch_days):
                continue
            if not _in_prefetch(item_rule, today, prefetch_days):
                continue
        playlist_today = date_in_range(today, playlist_rule.start_date, playlist_rule.end_date)
        raw_active = playlist_today and item_active(item_rule, moment)
        if not include_prefetch and not raw_active:
            continue
        if raw_active and row.get("exclusive"):
            exclusive_playlists.add(row["playlist_id"])
        candidates.append((row, raw_active))
    exclusive_active = bool(exclusive_playlists)
    overlap = len(exclusive_playlists) >= 2
    evaluated: list[tuple[dict, bool, bool]] = []
    for row, raw_active in candidates:
        covered = raw_active and exclusive_active and not row.get("exclusive")
        active = raw_active and not covered
        evaluated.append((row, active, covered))
    return evaluated, exclusive_active, overlap


def _safe_next_power_event(schedules: list[dict], moment: datetime) -> dict | None:
    try:
        return next_power_event(schedules, moment)
    except OverflowError:
        return None


def _preview_item(row: dict) -> dict:
    return {
        "item_id": row["id"],
        "playlist_id": row["playlist_id"],
        "playlist_name": row["playlist_name"],
        "name": row["original_name"],
        "kind": row["kind"],
        "exclusive": bool(row.get("exclusive")),
    }


def _preview_reason(
    *,
    mode: str,
    source: str,
    has_items: bool,
    exclusive_active: bool,
    has_covered: bool,
    overlap: bool,
) -> str:
    if mode == "blackout":
        if source == "override":
            return "当前处于临时黑屏覆盖状态，此时将保持黑屏"
        return "此时不在开关机计划时段内，屏幕将按计划黑屏"
    prefix = ""
    if source == "override":
        prefix = "当前处于临时开屏覆盖状态，"
    elif source == "schedule_no_blackout":
        prefix = "此时不在开关机计划时段内（已关闭软件黑屏），"
    if not has_items:
        return f"{prefix}此时没有生效的排期内容"
    if overlap:
        tail = "并覆盖了普通排期" if has_covered else "将按优先级合并播放"
        return f"{prefix}有多个独占排期同时生效，{tail}"
    if exclusive_active:
        tail = "，普通排期已被覆盖" if has_covered else ""
        return f"{prefix}由独占排期生效播放{tail}"
    return f"{prefix}按生效排期正常播放"


def build_preview(screen_id: str, at: str) -> dict | None:
    settings = get_settings()
    moment, at_text = parse_preview_at(at, settings.tz)
    bundle = load_preview(screen_id)
    if bundle is None:
        return None
    screen = bundle["screen"]
    power = power_view(screen, bundle["schedules"], moment)
    mode = power["mode"]
    source = power["source"]
    if mode == "blackout":
        items: list[dict] = []
        covered: list[dict] = []
        exclusive_active = False
        overlap = False
    else:
        evaluated, exclusive_active, overlap = _evaluate_items(
            bundle["items"],
            moment,
            include_prefetch=False,
        )
        items = [_preview_item(row) for row, active, _ in evaluated if active]
        covered = [_preview_item(row) for row, _, is_covered in evaluated if is_covered]
    reason = _preview_reason(
        mode=mode,
        source=source,
        has_items=bool(items),
        exclusive_active=exclusive_active,
        has_covered=bool(covered),
        overlap=overlap,
    )
    return {
        "screen_id": screen["id"],
        "screen_name": screen["name"],
        "timezone": settings.timezone_name,
        "at": at_text,
        "mode": mode,
        "source": source,
        "reason": reason,
        "items": items,
        "covered": covered,
        "overlap": overlap,
    }


def build_sync(screen_id: str, now: datetime | None = None) -> dict | None:
    bundle = load_playback(screen_id)
    if bundle is None:
        return None
    settings = get_settings()
    moment = now or datetime.now(settings.tz)
    screen = bundle["screen"]
    power = power_view(screen, bundle["schedules"], moment)
    evaluated, _, _ = _evaluate_items(
        bundle["items"],
        moment,
        include_prefetch=True,
        prefetch_days=settings.prefetch_days,
    )
    prepared: list[dict] = []
    for row, active, _ in evaluated:
        prepared.append(
            {
                "item_id": row["id"],
                "media_id": row["media_id"],
                "kind": row["kind"],
                "name": row["original_name"],
                "url": f"/api/tv/media/{row['media_id']}",
                "sha256": row["sha256"],
                "size_bytes": row["size_bytes"],
                "width": row.get("width"),
                "height": row.get("height"),
                "duration_ms": row.get("duration_ms"),
                "duration_sec": row.get("duration_sec"),
                "active": active,
                "exclusive": bool(row.get("exclusive")),
                "start_date": row.get("start_date") or None,
                "end_date": row.get("end_date") or None,
                "window_start": row.get("window_start") or None,
                "window_end": row.get("window_end") or None,
                "weekdays": list(parse_weekdays(row.get("weekdays"))),
                "playlist_start": row.get("playlist_start") or None,
                "playlist_end": row.get("playlist_end") or None,
                "playlist_name": row["playlist_name"],
                "priority": row["priority"],
            }
        )
    revision_blob = {
        "items": prepared,
        "power_mode": power["mode"],
        "power_source": power["source"],
        "schedule": power["schedule"],
    }
    revision = hashlib.sha256(
        json.dumps(revision_blob, ensure_ascii=False, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]
    return {
        "screen_id": screen["id"],
        "screen_name": screen["name"],
        "timezone": settings.timezone_name,
        "server_time": moment.isoformat(timespec="seconds"),
        "revision": revision,
        "poll_interval_sec": 60,
        "default_image_duration": settings.default_image_duration,
        "power": power,
        "commands": [
            {"id": row["id"], "type": row["type"], "created_at": row["created_at"]}
            for row in bundle["commands"]
        ],
        "items": prepared,
        "next_event": _safe_next_power_event(bundle["schedules"], moment),
    }


def server_clock() -> dict:
    settings = get_settings()
    moment = datetime.now(settings.tz)
    return {
        "timezone": settings.timezone_name,
        "server_time": moment.isoformat(timespec="seconds"),
        "stored_at": now_iso(),
    }
