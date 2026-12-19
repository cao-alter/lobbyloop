import base64
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.power_control import scheduler_tick
from tests.helpers import ADMIN_PASSWORD, HEADERS, TV_HEADERS, login

TZ = ZoneInfo("Asia/Shanghai")
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def shanghai_now():
    return datetime.now(TZ)


def including_window(now: datetime) -> tuple[str, str]:
    if now.hour == 23 and now.minute >= 58:
        return "23:50", "00:00"
    start = now.hour * 60 + now.minute
    end = start + 2
    return f"{start // 60:02d}:{start % 60:02d}", f"{end // 60:02d}:{end % 60:02d}"


def excluding_window(now: datetime) -> tuple[str, str]:
    minute = (now.hour * 60 + now.minute + 180) % (24 * 60)
    end = (minute + 1) % (24 * 60)
    return f"{minute // 60:02d}:{minute % 60:02d}", f"{end // 60:02d}:{end % 60:02d}"


def test_health_and_login_gate(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["timezone"] == "Asia/Shanghai"
    assert "password_warning" not in health.json()
    assert client.get("/api/dashboard").status_code == 401
    assert client.post("/api/login", json={"password": "nope"}, headers=HEADERS).status_code == 401
    assert client.post("/api/login", json={"password": ADMIN_PASSWORD}).status_code == 403
    page = client.get("/")
    assert page.status_code == 200
    assert "循环展播" in page.text
    assert "lorem" not in page.text.lower()
    login(client)
    assert client.get("/api/me").status_code == 200
    dashboard = client.get("/api/dashboard").json()
    assert dashboard["screens"][0]["id"] == "main"
    assert dashboard["screens"][0]["name"] == "默认屏幕"


def test_login_accepts_utf8_passwords(client, monkeypatch):
    password = "展播-只用于本地回归测试的中文密码"
    monkeypatch.setenv("ADMIN_PASSWORD", password)
    assert client.post("/api/login", json={"password": "不正确"}, headers=HEADERS).status_code == 401
    assert client.post("/api/login", json={"password": password}, headers=HEADERS).status_code == 200
    assert client.get("/api/dashboard").status_code == 200


def test_rate_limit(client, monkeypatch):
    now = 1000
    monkeypatch.setattr("app.auth.time", lambda: now)
    for _ in range(12):
        response = client.post("/api/login", json={"password": "wrong"}, headers=HEADERS)
        assert response.status_code == 401
    now += 1
    blocked = client.post("/api/login", json={"password": ADMIN_PASSWORD}, headers=HEADERS)
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"] == "599"
    now += 599
    login(client)


def test_media_playlist_and_tv_sync(client):
    login(client)
    bad = client.post(
        "/api/media",
        files={"file": ("notes.jpg", b"not a jpeg", "image/jpeg")},
        headers=HEADERS,
    )
    assert bad.status_code == 400
    uploaded = client.post(
        "/api/media",
        files={"file": ("大堂.png", PNG, "image/png")},
        headers=HEADERS,
    )
    assert uploaded.status_code == 200, uploaded.text
    media = uploaded.json()
    assert media["kind"] == "image"
    assert media["name"] == "大堂.png"
    downloaded = client.get(f"/api/media/{media['id']}/file")
    assert downloaded.status_code == 200
    assert downloaded.content == PNG

    playlist = client.post("/api/playlists", json={"name": "日常氛围"}, headers=HEADERS).json()
    saved = client.put(
        f"/api/playlists/{playlist['id']}",
        json={
            "name": "日常氛围",
            "enabled": True,
            "exclusive": False,
            "priority": 0,
            "screen_ids": ["main"],
        },
        headers=HEADERS,
    )
    assert saved.status_code == 200, saved.text
    now = shanghai_now()
    start, end = including_window(now)
    item = client.post(
        f"/api/playlists/{playlist['id']}/items",
        json={"media_id": media["id"], "duration_sec": 12, "window_start": start, "window_end": end},
        headers=HEADERS,
    )
    assert item.status_code == 200, item.text
    sync = client.get("/api/tv/sync?screen_id=main", headers=TV_HEADERS).json()
    assert sync["revision"]
    assert client.get("/api/tv/sync?screen_id=main", headers=TV_HEADERS).json()["revision"] == sync["revision"]
    active = [row for row in sync["items"] if row["active"]]
    assert len(active) == 1
    assert active[0]["duration_sec"] == 12
    file_from_tv = client.get(active[0]["url"], headers=TV_HEADERS)
    assert file_from_tv.content == PNG

    off_start, off_end = excluding_window(now)
    client.put(
        f"/api/items/{item.json()['id']}",
        json={"duration_sec": 12, "window_start": off_start, "window_end": off_end, "weekdays": [0, 1, 2, 3, 4, 5, 6]},
        headers=HEADERS,
    )
    quiet = client.get("/api/tv/sync?screen_id=main", headers=TV_HEADERS).json()
    assert quiet["items"] and quiet["items"][0]["active"] is False

    today = now.date()
    client.put(
        f"/api/items/{item.json()['id']}",
        json={
            "duration_sec": 8,
            "start_date": (today + timedelta(days=30)).isoformat(),
            "end_date": (today + timedelta(days=40)).isoformat(),
        },
        headers=HEADERS,
    )
    assert client.get("/api/tv/sync?screen_id=main", headers=TV_HEADERS).json()["items"] == []
    client.put(
        f"/api/items/{item.json()['id']}",
        json={
            "duration_sec": 8,
            "start_date": (today + timedelta(days=2)).isoformat(),
            "end_date": (today + timedelta(days=4)).isoformat(),
        },
        headers=HEADERS,
    )
    upcoming = client.get("/api/tv/sync?screen_id=main", headers=TV_HEADERS).json()["items"]
    assert len(upcoming) == 1 and upcoming[0]["active"] is False

    used = client.delete(f"/api/media/{media['id']}", headers=HEADERS)
    assert used.status_code == 409


def test_exclusive_playlist_covers_daily(client):
    login(client)
    media = client.post(
        "/api/media",
        files={"file": ("holiday.png", PNG, "image/png")},
        headers=HEADERS,
    ).json()
    daily = client.post("/api/playlists", json={"name": "日常"}, headers=HEADERS).json()
    holiday = client.post("/api/playlists", json={"name": "春节"}, headers=HEADERS).json()
    for playlist, exclusive, priority in ((daily, False, 0), (holiday, True, 10)):
        assert client.put(
            f"/api/playlists/{playlist['id']}",
            json={
                "name": playlist["name"],
                "enabled": True,
                "exclusive": exclusive,
                "priority": priority,
                "screen_ids": ["main"],
            },
            headers=HEADERS,
        ).status_code == 200
        assert client.post(
            f"/api/playlists/{playlist['id']}/items",
            json={"media_id": media["id"]},
            headers=HEADERS,
        ).status_code == 200
    items = client.get("/api/tv/sync?screen_id=main", headers=TV_HEADERS).json()["items"]
    active = [row for row in items if row["active"]]
    assert active and all(row["exclusive"] for row in active)
    assert any(not row["exclusive"] and not row["active"] for row in items)


def test_move_last_item_to_top_with_48_items(client):
    login(client)
    media = client.post("/api/media", files={"file": ("a.png", PNG, "image/png")}, headers=HEADERS).json()
    playlist = client.post("/api/playlists", json={"name": "四十八条"}, headers=HEADERS).json()
    ids = [
        client.post(
            f"/api/playlists/{playlist['id']}/items",
            json={"media_id": media["id"], "duration_sec": index + 1},
            headers=HEADERS,
        ).json()["id"]
        for index in range(48)
    ]
    assert [row["id"] for row in client.get(f"/api/playlists/{playlist['id']}", headers=HEADERS).json()["items"]] == ids

    # What the dashboard sends when the last item is moved to the top: the last id first, the rest untouched.
    saved = client.post(
        f"/api/playlists/{playlist['id']}/reorder",
        json={"ids": [ids[-1], *ids[:-1]]},
        headers=HEADERS,
    )
    assert saved.status_code == 200, saved.text
    expected = [ids[-1], *ids[:-1]]
    assert [row["id"] for row in saved.json()["items"]] == expected

    # A page reload reads the stored order back, and items 1-47 keep their relative order.
    refreshed = client.get(f"/api/playlists/{playlist['id']}", headers=HEADERS).json()["items"]
    assert [row["id"] for row in refreshed] == expected
    assert [row["duration_sec"] for row in refreshed] == [48, *range(1, 48)]


def test_reorder_rejects_a_stale_list(client):
    login(client)
    media = client.post("/api/media", files={"file": ("a.png", PNG, "image/png")}, headers=HEADERS).json()
    playlist = client.post("/api/playlists", json={"name": "旧顺序"}, headers=HEADERS).json()
    ids = [
        client.post(f"/api/playlists/{playlist['id']}/items", json={"media_id": media["id"]}, headers=HEADERS).json()["id"]
        for _ in range(3)
    ]
    assert client.post(
        f"/api/playlists/{playlist['id']}/reorder",
        json={"ids": ids[:-1]},
        headers=HEADERS,
    ).status_code == 400
    assert client.post(
        f"/api/playlists/{playlist['id']}/reorder",
        json={"ids": [ids[0], ids[0], ids[1], ids[2]]},
        headers=HEADERS,
    ).status_code == 400
    assert [row["id"] for row in client.get(f"/api/playlists/{playlist['id']}", headers=HEADERS).json()["items"]] == ids


def test_reorder_and_screen_schedule(client):
    login(client)
    media = client.post("/api/media", files={"file": ("a.png", PNG, "image/png")}, headers=HEADERS).json()
    playlist = client.post("/api/playlists", json={"name": "顺序"}, headers=HEADERS).json()
    client.put(
        f"/api/playlists/{playlist['id']}",
        json={"name": "顺序", "enabled": True, "screen_ids": ["main"]},
        headers=HEADERS,
    )
    first = client.post(f"/api/playlists/{playlist['id']}/items", json={"media_id": media["id"], "duration_sec": 3}, headers=HEADERS).json()
    second = client.post(f"/api/playlists/{playlist['id']}/items", json={"media_id": media["id"], "duration_sec": 9}, headers=HEADERS).json()
    reordered = client.post(
        f"/api/playlists/{playlist['id']}/reorder",
        json={"ids": [second["id"], first["id"]]},
        headers=HEADERS,
    )
    assert reordered.status_code == 200
    assert [row["id"] for row in reordered.json()["items"]] == [second["id"], first["id"]]

    now = shanghai_now()
    on_time, off_time = excluding_window(now)
    weekday = now.isoweekday() - 1
    days = []
    for index in range(7):
        days.append(
            {
                "weekday": index,
                "enabled": index == weekday,
                "on_time": on_time if index == weekday else None,
                "off_time": off_time if index == weekday else None,
            }
        )
    saved = client.put("/api/screens/main/schedule", json={"days": days}, headers=HEADERS)
    assert saved.status_code == 200, saved.text
    sync = client.get("/api/tv/sync?screen_id=main", headers=TV_HEADERS).json()
    assert sync["power"]["mode"] == "blackout"
    assert sync["power"]["source"] == "schedule"

    blackout = client.post("/api/screens/main/power", json={"action": "resume"}, headers=HEADERS)
    assert blackout.status_code == 200
    # Resume clears an override only. The timetable still says blackout.
    assert client.get("/api/tv/sync?screen_id=main", headers=TV_HEADERS).json()["power"]["mode"] == "blackout"

    open_days = []
    for index in range(7):
        open_days.append({"weekday": index, "enabled": False, "on_time": None, "off_time": None})
    client.put("/api/screens/main/schedule", json={"days": open_days}, headers=HEADERS)
    assert client.get("/api/tv/sync?screen_id=main", headers=TV_HEADERS).json()["power"]["mode"] == "play"
    forced = client.post("/api/screens/main/power", json={"action": "blackout"}, headers=HEADERS)
    assert forced.status_code == 200
    payload = client.get("/api/tv/sync?screen_id=main", headers=TV_HEADERS).json()
    assert payload["power"]["mode"] == "blackout"
    assert payload["power"]["source"] == "override"
    assert any(command["type"] == "local_sleep" for command in payload["commands"])
    # Resume earlier in this test also queued a command. Ack every pending id.
    ack = client.post(
        "/api/tv/ack",
        headers=TV_HEADERS,
        json={
            "screen_id": "main",
            "command_ids": [command["id"] for command in payload["commands"]],
            "results": [{"type": "local_sleep", "ok": True, "device_admin": False, "detail": "只能黑屏"}],
        },
    )
    assert ack.status_code == 200
    assert client.get("/api/tv/sync?screen_id=main", headers=TV_HEADERS).json()["commands"] == []
    detail = client.get("/api/screens/main", headers=HEADERS).json()
    assert detail["diagnostics"]["blackout"]["status"] == "ok"
    assert detail["diagnostics"]["device_admin"]["status"] == "fail"


def test_heartbeat_fake_tv_and_power_buttons(client, tmp_path):
    login(client)
    beat = client.post(
        "/api/tv/heartbeat",
        headers=TV_HEADERS,
        json={
            "screen_id": "main",
            "app_version": "1.0.0",
            "mode": "playing",
            "current_media_name": "大堂氛围",
            "cache_count": 2,
            "cache_bytes": 2048,
            "free_bytes": 4096,
            "device_admin": True,
            "ip": "192.0.2.50",
        },
    )
    assert beat.status_code == 200
    screen = client.get("/api/dashboard", headers=HEADERS).json()["screens"][0]
    assert screen["online"] is True
    assert screen["current_media_name"] == "大堂氛围"
    assert screen["player_ip"] == "192.0.2.50"
    assert screen["diagnostics"]["device_admin"]["status"] == "ok"

    updated = client.put(
        "/api/screens/main",
        json={
            "name": "默认屏幕",
            "tv_ip": "192.0.2.20",
            "mac": "02:00:00:00:00:01",
            "adb_port": 5555,
            "wol_enabled": False,
            "adb_sleep_enabled": True,
            "adb_wake_enabled": True,
            "blackout_enabled": True,
            "notes": "前台",
        },
        headers=HEADERS,
    )
    assert updated.status_code == 200, updated.text
    slept = client.post("/api/screens/main/power", json={"action": "sleep"}, headers=HEADERS)
    assert slept.status_code == 200, slept.text
    assert slept.json()["results"][0]["success"] is True
    assert "ms" in slept.json()["results"][0]["message"]
    adb_log = (tmp_path / "adb.log").read_text(encoding="utf-8")
    assert "KEYCODE_POWER" in adb_log
    assert "cmd power sleep" not in adb_log
    assert sum(1 for line in adb_log.splitlines() if line.startswith("connect ")) == 1
    detail = client.get("/api/screens/main", headers=HEADERS).json()
    assert detail["diagnostics"]["adb_sleep"]["status"] == "ok"
    assert detail["diagnostics"]["power_method"]["detail"].startswith("adb_power")

    missing_mac = client.put(
        "/api/screens/main",
        json={
            "name": "默认屏幕",
            "tv_ip": "192.0.2.20",
            "mac": "",
            "adb_port": 5555,
            "wol_enabled": True,
            "adb_sleep_enabled": True,
            "adb_wake_enabled": True,
            "blackout_enabled": True,
        },
        headers=HEADERS,
    )
    assert missing_mac.status_code == 200
    wol = client.post("/api/screens/main/power", json={"action": "wol"}, headers=HEADERS)
    assert wol.status_code == 200
    assert wol.json()["results"][0]["success"] is False

    now = datetime(2026, 11, 12, 21, 0, 15, tzinfo=TZ)
    weekday = now.isoweekday() - 1
    days = []
    for index in range(7):
        days.append(
            {
                "weekday": index,
                "enabled": index == weekday,
                "on_time": "10:00" if index == weekday else None,
                "off_time": "21:00" if index == weekday else None,
            }
        )
    assert client.put("/api/screens/main/schedule", json={"days": days}, headers=HEADERS).status_code == 200
    # Wake is disabled so the scheduled off does not also depend on a broadcast.
    client.put(
        "/api/screens/main",
        json={
            "name": "默认屏幕",
            "tv_ip": "192.0.2.20",
            "mac": "",
            "adb_port": 5555,
            "wol_enabled": False,
            "adb_sleep_enabled": True,
            "adb_wake_enabled": True,
            "blackout_enabled": True,
        },
        headers=HEADERS,
    )
    log_path = tmp_path / "adb.log"
    (tmp_path / "adb-state").write_text("Awake", encoding="utf-8")
    before = log_path.read_text(encoding="utf-8").count("KEYCODE_POWER")
    outcomes = scheduler_tick(now)
    assert outcomes and outcomes[0]["action"] == "cycle_off"
    assert outcomes[0]["skipped"] is False
    after = log_path.read_text(encoding="utf-8").count("KEYCODE_POWER")
    assert after == before + 1
    scheduler_tick(now)
    assert log_path.read_text(encoding="utf-8").count("KEYCODE_POWER") == after

    probed = client.post("/api/screens/main/probe", headers=HEADERS)
    assert probed.status_code == 200
    assert probed.json()["diagnostics"]["adb"]["status"] == "ok"


def test_tv_token_and_unknown_screen(client, monkeypatch):
    login(client)
    monkeypatch.setenv("TV_API_TOKEN", "alternate-test-token")
    assert client.get("/api/tv/sync?screen_id=main").status_code == 401
    allowed = client.get("/api/tv/sync?screen_id=main", headers={"X-TV-Token": "alternate-test-token"})
    assert allowed.status_code == 200
    assert client.get("/api/tv/sync?screen_id=missing", headers={"X-TV-Token": "alternate-test-token"}).status_code == 404
    created = client.post("/api/screens", json={"id": "lobby", "name": "走廊屏"}, headers=HEADERS)
    assert created.status_code == 200
    duplicate = client.post("/api/screens", json={"id": "lobby", "name": "走廊屏"}, headers=HEADERS)
    assert duplicate.status_code == 409
