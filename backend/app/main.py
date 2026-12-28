"""HTTP API and admin UI. One process, one SQLite file, scheduler included."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import auth, media_store, power_control, repo
from app.config import get_settings
from app.power_control import BusyError
from app.schedule import crossed_minute, next_power_event, scheduler_wait_seconds
from app.sync import build_preview, build_sync, power_view
from app.validate import (
    adb_port,
    date_pair,
    normalize_mac,
    notes_text,
    optional_bounded_int,
    optional_host,
    priority_value,
    required_name,
    screen_id as parse_screen_id,
    weekdays_or_all,
    window_pair,
)
from app.version import VERSION

log = logging.getLogger("signage")
STATIC_DIR = Path(__file__).resolve().parent / "static"
ADMIN_HEADER = "signage"


def _json_error(status: int, detail: str) -> HTTPException:
    return HTTPException(status_code=status, detail=detail)


async def _json(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception as exc:
        raise _json_error(400, "请求格式不正确") from exc
    if not isinstance(data, dict):
        raise _json_error(400, "请求格式不正确")
    return data


def _guard(request: Request) -> None:
    try:
        auth.require_admin(request)
    except HTTPException:
        raise


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except BusyError as exc:
        raise _json_error(409, str(exc)) from exc
    except ValueError as exc:
        raise _json_error(400, str(exc)) from exc


def public_screen(row: dict) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "tv_ip": row.get("tv_ip") or "",
        "mac": row.get("mac") or "",
        "adb_port": row.get("adb_port") or 5555,
        "wol_enabled": bool(row.get("wol_enabled")),
        "adb_sleep_enabled": bool(row.get("adb_sleep_enabled")),
        "adb_wake_enabled": bool(row.get("adb_wake_enabled")),
        "blackout_enabled": bool(row.get("blackout_enabled")),
        "notes": row.get("notes") or "",
        "override_mode": row.get("override_mode"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def public_media(row: dict) -> dict:
    return {
        "id": row["id"],
        "name": row["original_name"],
        "kind": row["kind"],
        "mime": row["mime"],
        "size_bytes": row["size_bytes"],
        "width": row.get("width"),
        "height": row.get("height"),
        "duration_ms": row.get("duration_ms"),
        "sha256": row["sha256"],
        "created_at": row["created_at"],
        "thumb": f"/api/media/{row['id']}/thumb",
    }


def public_playlist(row: dict, with_items: bool = False) -> dict:
    payload = {
        "id": row["id"],
        "name": row["name"],
        "enabled": bool(row.get("enabled")),
        "exclusive": bool(row.get("exclusive")),
        "priority": row.get("priority") or 0,
        "start_date": row.get("start_date"),
        "end_date": row.get("end_date"),
        "screen_ids": row.get("screen_ids") or [],
        "item_count": row.get("item_count", len(row.get("items") or [])),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if with_items:
        payload["default_image_duration"] = min(3600, get_settings().default_image_duration)
        payload["items"] = [public_item(item) for item in row.get("items") or []]
    return payload


def public_item(row: dict) -> dict:
    weekdays = [int(part) for part in str(row.get("weekdays") or "").split(",") if part != ""]
    return {
        "id": row["id"],
        "playlist_id": row["playlist_id"],
        "media_id": row["media_id"],
        "name": row.get("original_name") or "",
        "kind": row.get("kind") or "",
        "sort_order": row.get("sort_order") or 0,
        "duration_sec": row.get("duration_sec"),
        "duration_ms": row.get("duration_ms"),
        "size_bytes": row.get("size_bytes"),
        "start_date": row.get("start_date"),
        "end_date": row.get("end_date"),
        "window_start": row.get("window_start"),
        "window_end": row.get("window_end"),
        "weekdays": weekdays,
        "thumb": f"/api/media/{row['media_id']}/thumb",
    }


def public_log(row: dict) -> dict:
    return {
        "id": row["id"],
        "screen_id": row.get("screen_id"),
        "screen_name": row.get("screen_name") or "",
        "action": row["action"],
        "method": row["method"],
        "success": bool(row["success"]),
        "message": row.get("message") or "",
        "created_at": row["created_at"],
    }


def _online(reported_at: str | None, now: datetime) -> bool:
    if not reported_at:
        return False
    try:
        seen = datetime.fromisoformat(reported_at)
    except ValueError:
        return False
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=now.tzinfo)
    return (now - seen).total_seconds() <= get_settings().heartbeat_online_sec


def _item_fields(data: dict) -> dict:
    start_date, end_date = date_pair(data.get("start_date"), data.get("end_date"))
    window_start, window_end = window_pair(data.get("window_start"), data.get("window_end"))
    return {
        "duration_sec": optional_bounded_int(data.get("duration_sec"), "停留秒数", 1, 3600),
        "start_date": start_date,
        "end_date": end_date,
        "window_start": window_start,
        "window_end": window_end,
        "weekdays": weekdays_or_all(data.get("weekdays")),
    }


def _schedule_days(data: dict) -> list[dict]:
    days = data.get("days")
    if not isinstance(days, list) or len(days) != 7:
        raise ValueError("请提交周一到周日共 7 天")
    seen: set[int] = set()
    parsed = []
    for raw in days:
        if not isinstance(raw, dict):
            raise ValueError("开关机时间格式不正确")
        try:
            weekday = int(raw.get("weekday"))
        except (TypeError, ValueError) as exc:
            raise ValueError("星期格式不正确") from exc
        if weekday < 0 or weekday > 6 or weekday in seen:
            raise ValueError("星期需要是不重复的 0 到 6")
        seen.add(weekday)
        enabled = bool(raw.get("enabled"))
        on_time, off_time = window_pair(raw.get("on_time"), raw.get("off_time"))
        if enabled and (not on_time or not off_time):
            raise ValueError("启用的那天需要同时填写开机和关机时间")
        parsed.append(
            {"weekday": weekday, "enabled": enabled, "on_time": on_time, "off_time": off_time}
        )
    return parsed


def _screen_fields(data: dict) -> dict:
    return {
        "name": required_name(data.get("name"), "屏幕名称"),
        "tv_ip": optional_host(data.get("tv_ip")),
        "mac": normalize_mac(data.get("mac")),
        "adb_port": adb_port(data.get("adb_port")),
        "wol_enabled": bool(data.get("wol_enabled", True)),
        "adb_sleep_enabled": bool(data.get("adb_sleep_enabled", True)),
        "adb_wake_enabled": bool(data.get("adb_wake_enabled", True)),
        "blackout_enabled": bool(data.get("blackout_enabled", True)),
        "notes": notes_text(data.get("notes")),
    }


def _playlist_update(data: dict) -> tuple[dict, list[str]]:
    start_date, end_date = date_pair(data.get("start_date"), data.get("end_date"))
    raw_ids = data.get("screen_ids") or []
    if not isinstance(raw_ids, list):
        raise ValueError("屏幕列表格式不正确")
    fields = {
        "name": required_name(data.get("name"), "排期名称"),
        "enabled": bool(data.get("enabled", True)),
        "exclusive": bool(data.get("exclusive", False)),
        "priority": priority_value(data.get("priority")),
        "start_date": start_date,
        "end_date": end_date,
    }
    return fields, [parse_screen_id(str(item)) for item in raw_ids]


async def scheduler_loop(stop: asyncio.Event) -> None:
    while not stop.is_set():
        settings = get_settings()
        started = datetime.now(settings.tz)
        try:
            await asyncio.to_thread(power_control.scheduler_tick)
        except Exception:
            log.exception("power scheduler tick failed")
        if stop.is_set():
            break
        finished = datetime.now(settings.tz)
        if crossed_minute(started, finished):
            log.info("power scheduler ticking again; the last pass crossed a minute")
            continue
        delay = scheduler_wait_seconds(finished, settings.scheduler_interval_sec)
        try:
            await asyncio.wait_for(stop.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.validate_credentials()
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    repo.init_db()
    repo.seed_if_empty()
    stop = asyncio.Event()
    task = None
    logging.getLogger("signage").setLevel(logging.INFO)
    if settings.scheduler_enabled:
        task = asyncio.create_task(scheduler_loop(stop))
        log.info(
            "power scheduler started, aligned to each minute, poll at most every %ss",
            settings.scheduler_interval_sec,
        )
    try:
        yield
    finally:
        stop.set()
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


def create_app() -> FastAPI:
    app = FastAPI(title="LobbyLoop", version=VERSION, docs_url=None, redoc_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        path = request.url.path
        if path.startswith("/api/") and "/file" not in path and not path.startswith("/api/tv/media") and "/thumb" not in path:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    def health():
        settings = get_settings()
        now = datetime.now(settings.tz)
        return {
            "ok": True,
            "version": VERSION,
            "timezone": settings.timezone_name,
            "time": now.isoformat(timespec="seconds"),
        }

    @app.post("/api/login")
    async def login_route(request: Request, response: Response):
        if request.headers.get("x-requested-with") != ADMIN_HEADER:
            raise _json_error(403, "缺少管理请求头")
        data = await _json(request)
        token = await run_in_threadpool(auth.login, str(data.get("password") or ""), auth.client_ip(request))
        auth.set_session_cookie(request, response, token)
        settings = get_settings()
        return {"ok": True, "version": VERSION, "password_warning": settings.password_warning()}

    @app.post("/api/logout")
    def logout_route(request: Request, response: Response):
        _guard(request)
        auth.logout(request)
        auth.clear_session_cookie(request, response)
        return {"ok": True}

    @app.get("/api/me")
    def me_route(request: Request):
        _guard(request)
        settings = get_settings()
        return {
            "ok": True,
            "version": VERSION,
            "timezone": settings.timezone_name,
            "password_warning": settings.password_warning(),
            "tv_token_required": bool(settings.tv_api_token),
        }

    @app.get("/api/dashboard")
    def dashboard(request: Request):
        _guard(request)
        settings = get_settings()
        now = datetime.now(settings.tz)
        beats = repo.list_heartbeats()
        totals = repo.counts()
        screens = []
        for screen in repo.list_screens():
            beat = beats.get(screen["id"])
            schedules = repo.list_schedules(screen["id"])
            power = power_view(screen, schedules, now)
            screens.append(
                {
                    **public_screen(screen),
                    "online": _online(beat.get("reported_at") if beat else None, now),
                    "last_seen": beat.get("reported_at") if beat else None,
                    "playback_mode": beat.get("mode") if beat else None,
                    "current_media_name": beat.get("current_media_name") if beat else None,
                    "app_version": beat.get("app_version") if beat else None,
                    "cache_count": beat.get("cache_count") if beat else None,
                    "cache_bytes": beat.get("cache_bytes") if beat else None,
                    "free_bytes": beat.get("free_bytes") if beat else None,
                    "device_admin": bool(beat.get("device_admin")) if beat else None,
                    "heartbeat_message": beat.get("message") if beat else "",
                    "player_ip": beat.get("ip") if beat else "",
                    "power_mode": power["mode"],
                    "power_source": power["source"],
                    "schedule_playing": power["schedule_playing"],
                    "next_event": next_power_event(schedules, now),
                    "diagnostics": power_control.diagnostics_map(screen["id"]),
                }
            )
        return {
            "server_time": now.isoformat(timespec="seconds"),
            "timezone": settings.timezone_name,
            "version": VERSION,
            "password_warning": settings.password_warning(),
            "tv_token_required": bool(settings.tv_api_token),
            **totals,
            "screens": screens,
            "recent_logs": [public_log(row) for row in repo.list_logs(limit=12)],
        }

    @app.get("/api/media")
    def media_list(request: Request):
        _guard(request)
        return {"media": [public_media(row) for row in repo.list_media()]}

    @app.post("/api/media")
    async def media_upload(request: Request, file: UploadFile = File(...)):
        _guard(request)
        ext = media_store.extension_for(file.filename)
        if ext is None:
            raise _json_error(400, "只支持 JPG、PNG、WEBP 图片，以及 MP4、WEBM、MKV、MOV 视频")
        kind, mime = media_store.EXT_INFO[ext]
        media_id = secrets.token_hex(8)
        settings = get_settings()
        dest = settings.media_dir / f"{media_id}{ext}"
        thumb = media_store.thumb_path(media_id)
        max_bytes = settings.max_upload_mb * 1024 * 1024
        digest = hashlib.sha256()
        size = 0
        try:
            with dest.open("wb") as handle:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise _json_error(413, f"文件超过 {settings.max_upload_mb} MB")
                    digest.update(chunk)
                    handle.write(chunk)
            if size <= 0:
                raise _json_error(400, "文件是空的")
            if not media_store.sniff_ok(dest, kind):
                raise _json_error(400, "文件内容与扩展名不符")
            meta = media_store.probe_media(dest)
            media_store.make_thumb(dest, thumb, kind)
            record = repo.insert_media(
                {
                    "id": media_id,
                    "original_name": media_store.clean_filename(file.filename),
                    "ext": ext,
                    "mime": mime,
                    "kind": kind,
                    "size_bytes": size,
                    "width": meta.get("width"),
                    "height": meta.get("height"),
                    "duration_ms": meta.get("duration_ms"),
                    "sha256": digest.hexdigest(),
                }
            )
            return public_media(record)
        except Exception:
            dest.unlink(missing_ok=True)
            thumb.unlink(missing_ok=True)
            raise

    @app.delete("/api/media/{media_id}")
    def media_delete(media_id: str, request: Request):
        _guard(request)
        try:
            media = repo.delete_media(media_id)
        except ValueError as exc:
            status = 404 if "找不到" in str(exc) else 409
            raise _json_error(status, str(exc)) from exc
        media_store.media_path(media).unlink(missing_ok=True)
        media_store.thumb_path(media_id).unlink(missing_ok=True)
        return {"ok": True}

    def _media_response(media_id: str, thumb: bool) -> FileResponse:
        media = repo.get_media(media_id)
        if media is None:
            raise _json_error(404, "找不到这个素材")
        if thumb:
            path = media_store.thumb_path(media_id)
            if not path.exists():
                raise _json_error(404, "还没有缩略图")
            return FileResponse(path, media_type="image/jpeg")
        path = media_store.media_path(media)
        if not path.exists():
            raise _json_error(404, "文件不在磁盘上")
        return FileResponse(path, media_type=media["mime"], filename=media["original_name"])

    @app.get("/api/media/{media_id}/file")
    def media_file(media_id: str, request: Request):
        _guard(request)
        return _media_response(media_id, thumb=False)

    @app.get("/api/media/{media_id}/thumb")
    def media_thumb(media_id: str, request: Request):
        _guard(request)
        return _media_response(media_id, thumb=True)

    @app.get("/api/playlists")
    def playlists(request: Request):
        _guard(request)
        return {"playlists": [public_playlist(row) for row in repo.list_playlists()]}

    @app.post("/api/playlists")
    async def playlist_create(request: Request):
        _guard(request)
        data = await _json(request)
        try:
            name = required_name(data.get("name"), "排期名称")
            created = repo.create_playlist(name)
        except ValueError as exc:
            raise _json_error(400, str(exc)) from exc
        return public_playlist(created, with_items=True)

    @app.get("/api/playlists/{playlist_id}")
    def playlist_get(playlist_id: str, request: Request):
        _guard(request)
        playlist = repo.get_playlist(playlist_id)
        if playlist is None:
            raise _json_error(404, "找不到这个排期")
        return public_playlist(playlist, with_items=True)

    @app.put("/api/playlists/{playlist_id}")
    async def playlist_put(playlist_id: str, request: Request):
        _guard(request)
        data = await _json(request)
        try:
            fields, screen_ids = _playlist_update(data)
            saved = repo.update_playlist(playlist_id, fields, screen_ids)
        except ValueError as exc:
            status = 404 if "找不到这个排期" in str(exc) else 400
            raise _json_error(status, str(exc)) from exc
        return public_playlist(saved, with_items=True)

    @app.delete("/api/playlists/{playlist_id}")
    def playlist_delete(playlist_id: str, request: Request):
        _guard(request)
        try:
            repo.delete_playlist(playlist_id)
        except ValueError as exc:
            raise _json_error(404, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/playlists/{playlist_id}/duplicate")
    async def playlist_duplicate(playlist_id: str, request: Request):
        _guard(request)
        raw_body = await request.body()
        data = await _json(request) if raw_body.strip() else {}
        try:
            duplicated = repo.duplicate_playlist(playlist_id, data.get("name"))
        except ValueError as exc:
            status = 404 if "找不到这个排期" in str(exc) else 400
            raise _json_error(status, str(exc)) from exc
        return public_playlist(duplicated, with_items=True)

    @app.post("/api/playlists/{playlist_id}/items")
    async def item_create(playlist_id: str, request: Request):
        _guard(request)
        data = await _json(request)
        media_id = str(data.get("media_id") or "")
        try:
            fields = _item_fields(data)
            item = repo.add_item(playlist_id, media_id, fields)
        except ValueError as exc:
            raise _json_error(400, str(exc)) from exc
        return public_item(item)

    @app.post("/api/playlists/{playlist_id}/items/batch")
    async def items_batch_create(playlist_id: str, request: Request):
        _guard(request)
        data = await _json(request)
        media_ids = data.get("media_ids")
        try:
            playlist = repo.add_items(playlist_id, media_ids)
        except ValueError as exc:
            status = 404 if "找不到这个排期" in str(exc) else 400
            raise _json_error(status, str(exc)) from exc
        return public_playlist(playlist, with_items=True)

    @app.put("/api/items/{item_id}")
    async def item_put(item_id: str, request: Request):
        _guard(request)
        data = await _json(request)
        try:
            fields = _item_fields(data)
            item = repo.update_item(item_id, fields)
        except ValueError as exc:
            status = 404 if "找不到" in str(exc) else 400
            raise _json_error(status, str(exc)) from exc
        return public_item(item)

    @app.delete("/api/items/{item_id}")
    def item_delete(item_id: str, request: Request):
        _guard(request)
        try:
            repo.delete_item(item_id)
        except ValueError as exc:
            raise _json_error(404, str(exc)) from exc
        return {"ok": True}

    @app.put("/api/playlists/{playlist_id}/image-duration")
    async def playlist_image_duration(playlist_id: str, request: Request):
        _guard(request)
        data = await _json(request)
        seconds = data.get("duration_sec")
        ids = data.get("item_ids")
        if type(seconds) is not int or not 1 <= seconds <= 3600:
            raise _json_error(400, "图片时长必须是 1 至 3600 的整数")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) and i for i in ids):
            raise _json_error(400, "请提供排期中的图片条目")
        try:
            repo.set_image_duration(playlist_id, ids, seconds)
        except ValueError as exc:
            raise _json_error(409, str(exc)) from exc
        playlist = repo.get_playlist(playlist_id)
        if playlist is None:
            raise _json_error(404, "找不到这个排期")
        return public_playlist(playlist, with_items=True)

    @app.post("/api/playlists/{playlist_id}/reorder")
    async def item_reorder(playlist_id: str, request: Request):
        _guard(request)
        data = await _json(request)
        ids = data.get("ids")
        if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
            raise _json_error(400, "排序列表格式不正确")
        try:
            repo.reorder_items(playlist_id, ids)
        except ValueError as exc:
            raise _json_error(400, str(exc)) from exc
        playlist = repo.get_playlist(playlist_id)
        if playlist is None:
            raise _json_error(404, "找不到这个排期")
        return public_playlist(playlist, with_items=True)

    @app.get("/api/screens")
    def screens(request: Request):
        _guard(request)
        return {"screens": [public_screen(row) for row in repo.list_screens()]}

    @app.post("/api/screens")
    async def screen_create(request: Request):
        _guard(request)
        data = await _json(request)
        try:
            created = repo.create_screen(parse_screen_id(str(data.get("id") or "")), required_name(data.get("name"), "屏幕名称"))
        except ValueError as exc:
            status = 409 if "已经存在" in str(exc) else 400
            raise _json_error(status, str(exc)) from exc
        return public_screen(created)

    def _screen_detail(screen_id: str) -> dict:
        screen = repo.get_screen(screen_id)
        if screen is None:
            raise _json_error(404, "找不到这块屏幕")
        settings = get_settings()
        now = datetime.now(settings.tz)
        schedules = repo.list_schedules(screen_id)
        beat = repo.get_heartbeat(screen_id)
        preview = build_sync(screen_id, now)
        return {
            "screen": public_screen(screen),
            "schedules": power_view(screen, schedules, now)["schedule"],
            "diagnostics": power_control.diagnostics_map(screen_id),
            "logs": [public_log(row) for row in repo.list_logs(screen_id, limit=40)],
            "last_success": None
            if (success := power_control.latest_success(screen_id)) is None
            else public_log(success),
            "heartbeat": None
            if beat is None
            else {
                "reported_at": beat["reported_at"],
                "online": _online(beat["reported_at"], now),
                "app_version": beat.get("app_version"),
                "ip": beat.get("ip"),
                "mode": beat.get("mode"),
                "current_item_id": beat.get("current_item_id"),
                "current_media_name": beat.get("current_media_name"),
                "cache_count": beat.get("cache_count"),
                "cache_bytes": beat.get("cache_bytes"),
                "free_bytes": beat.get("free_bytes"),
                "device_admin": bool(beat.get("device_admin")),
                "revision": beat.get("revision"),
                "message": beat.get("message") or "",
            },
            "preview": preview,
            "server_time": now.isoformat(timespec="seconds"),
            "timezone": settings.timezone_name,
        }

    @app.get("/api/screens/{screen_id}")
    def screen_get(screen_id: str, request: Request):
        _guard(request)
        return _screen_detail(screen_id)

    @app.get("/api/screens/{screen_id}/preview")
    def screen_preview(screen_id: str, request: Request, at: str | None = None):
        _guard(request)
        try:
            result = build_preview(screen_id, at or "")
        except ValueError as exc:
            raise _json_error(400, str(exc)) from exc
        if result is None:
            raise _json_error(404, "找不到这块屏幕")
        return result

    @app.put("/api/screens/{screen_id}")
    async def screen_put(screen_id: str, request: Request):
        _guard(request)
        data = await _json(request)
        try:
            repo.update_screen(screen_id, _screen_fields(data))
        except ValueError as exc:
            status = 404 if "找不到" in str(exc) else 400
            raise _json_error(status, str(exc)) from exc
        return _screen_detail(screen_id)

    @app.delete("/api/screens/{screen_id}")
    def screen_delete(screen_id: str, request: Request):
        _guard(request)
        try:
            repo.delete_screen(screen_id)
        except ValueError as exc:
            raise _json_error(404, str(exc)) from exc
        return {"ok": True}

    @app.put("/api/screens/{screen_id}/schedule")
    async def schedule_put(screen_id: str, request: Request):
        _guard(request)
        data = await _json(request)
        try:
            repo.replace_schedules(screen_id, _schedule_days(data))
        except ValueError as exc:
            status = 404 if "找不到" in str(exc) else 400
            raise _json_error(status, str(exc)) from exc
        return _screen_detail(screen_id)

    @app.post("/api/screens/{screen_id}/power")
    async def power_post(screen_id: str, request: Request):
        _guard(request)
        data = await _json(request)
        action = str(data.get("action") or "")
        allowed = {"sleep", "wakeup", "wol", "blackout", "resume", "mitv"}
        if action not in allowed:
            raise _json_error(400, "不认识的电源动作")
        background = action in {"sleep", "wakeup"} and power_control.requests_return_immediately()
        result = _call(power_control.perform, screen_id, action, background=background)
        result["detail"] = _screen_detail(screen_id)
        return result

    @app.post("/api/screens/{screen_id}/probe")
    def probe_post(screen_id: str, request: Request):
        _guard(request)
        _call(power_control.probe_screen, screen_id)
        return _screen_detail(screen_id)

    @app.get("/api/tv/sync")
    def tv_sync(request: Request, screen_id: str = "main"):
        auth.require_tv(request)
        payload = build_sync(screen_id)
        if payload is None:
            raise _json_error(404, "找不到这块屏幕")
        return payload

    @app.get("/api/tv/media/{media_id}")
    def tv_media(media_id: str, request: Request):
        auth.require_tv(request)
        return _media_response(media_id, thumb=False)

    @app.post("/api/tv/heartbeat")
    async def tv_heartbeat(request: Request):
        auth.require_tv(request)
        data = await _json(request)
        screen_key = str(data.get("screen_id") or "")
        if repo.get_screen(screen_key) is None:
            raise _json_error(404, "找不到这块屏幕")
        mode = str(data.get("mode") or "idle")[:40]
        if mode not in {"playing", "idle", "blackout", "asleep", "error"}:
            mode = "idle"
        reported_ip = str(data.get("ip") or "").strip()[:64]
        if not reported_ip and request.client:
            reported_ip = request.client.host or ""
        device_admin = data.get("device_admin")
        repo.upsert_heartbeat(
            screen_key,
            {
                "app_version": str(data.get("app_version") or "")[:40],
                "ip": reported_ip,
                "mode": mode,
                "current_item_id": str(data.get("current_item_id") or "")[:80],
                "current_media_name": str(data.get("current_media_name") or "")[:180],
                "cache_count": data.get("cache_count") if isinstance(data.get("cache_count"), int) else None,
                "cache_bytes": data.get("cache_bytes") if isinstance(data.get("cache_bytes"), int) else None,
                "free_bytes": data.get("free_bytes") if isinstance(data.get("free_bytes"), int) else None,
                "device_admin": bool(device_admin),
                "revision": str(data.get("revision") or "")[:64],
                "message": str(data.get("message") or "")[:500],
            },
        )
        if isinstance(device_admin, bool):
            power_control.note_heartbeat(screen_key, mode, device_admin)
        else:
            power_control.note_heartbeat(screen_key, mode, None)
        return {"ok": True}

    @app.post("/api/tv/ack")
    async def tv_ack(request: Request):
        auth.require_tv(request)
        data = await _json(request)
        screen_key = str(data.get("screen_id") or "")
        if repo.get_screen(screen_key) is None:
            raise _json_error(404, "找不到这块屏幕")
        raw_ids = data.get("command_ids") or []
        if not isinstance(raw_ids, list):
            raise _json_error(400, "command_ids 格式不正确")
        try:
            ids = [int(item) for item in raw_ids]
        except (TypeError, ValueError) as exc:
            raise _json_error(400, "command_ids 格式不正确") from exc
        repo.ack_commands(screen_key, ids)
        for result in data.get("results") or []:
            if not isinstance(result, dict):
                continue
            if result.get("type") in {"local_sleep", "blackout"} and result.get("ok"):
                detail = str(result.get("detail") or "播放器确认已执行息屏")
                repo.set_diag(screen_key, "blackout", "ok", detail[:1000])
                if result.get("device_admin") is True:
                    repo.set_diag(screen_key, "device_admin", "ok", "播放器已用设备管理员息屏")
                elif result.get("device_admin") is False and result.get("type") == "local_sleep":
                    repo.set_diag(
                        screen_key,
                        "device_admin",
                        "fail",
                        "播放器没有设备管理员权限，只能黑屏，不能关掉背光",
                    )
        return {"ok": True}

    app.mount("/assets", StaticFiles(directory=STATIC_DIR), name="assets")

    @app.get("/")
    def index():
        response = FileResponse(STATIC_DIR / "index.html")
        response.headers["Cache-Control"] = "no-store"
        return response

    return app


app = create_app()
