from datetime import datetime
import sqlite3

import pytest

from app import db, repo
from app.config import get_settings
from app.sync import build_sync
from tests.helpers import HEADERS, login

PREVIEW_KEYS = {
    "screen_id",
    "screen_name",
    "timezone",
    "at",
    "mode",
    "source",
    "reason",
    "items",
    "covered",
    "overlap",
}
PREVIEW_ITEM_KEYS = {"item_id", "playlist_id", "playlist_name", "name", "kind", "exclusive"}


def _make_media(media_id: str, index: int = 0, kind: str = "image") -> dict:
    is_video = kind == "video"
    return repo.insert_media(
        {
            "id": media_id,
            "original_name": f"clip-{index:02d}.mp4" if is_video else f"photo-{index:02d}.jpg",
            "ext": ".mp4" if is_video else ".jpg",
            "mime": "video/mp4" if is_video else "image/jpeg",
            "kind": kind,
            "size_bytes": 2048 + index,
            "width": 1920,
            "height": 1080,
            "duration_ms": 15000 if is_video else None,
            "sha256": f"{index + 1:064x}",
        }
    )


def _create_playlist(client, name: str, **overrides) -> str:
    created = client.post("/api/playlists", json={"name": name}, headers=HEADERS)
    assert created.status_code == 200, created.text
    playlist_id = created.json()["id"]
    if overrides:
        payload = {
            "name": name,
            "enabled": True,
            "exclusive": False,
            "priority": 0,
            "start_date": None,
            "end_date": None,
            "screen_ids": [],
            **overrides,
        }
        updated = client.put(f"/api/playlists/{playlist_id}", json=payload, headers=HEADERS)
        assert updated.status_code == 200, updated.text
    return playlist_id


def _add_item(client, playlist_id: str, media_id: str, **fields) -> dict:
    resp = client.post(
        f"/api/playlists/{playlist_id}/items",
        json={"media_id": media_id, **fields},
        headers=HEADERS,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_duplicate_requires_auth_and_valid_input(client):
    playlist_id = repo.create_playlist("源排期")["id"]

    unauth = client.post(f"/api/playlists/{playlist_id}/duplicate", json={}, headers=HEADERS)
    assert unauth.status_code == 401

    login(client)
    no_header = client.post(f"/api/playlists/{playlist_id}/duplicate", json={})
    assert no_header.status_code in (400, 403)

    missing = client.post("/api/playlists/missing-id/duplicate", json={}, headers=HEADERS)
    assert missing.status_code == 404

    bad_json = client.post(
        f"/api/playlists/{playlist_id}/duplicate",
        content="not-json",
        headers={**HEADERS, "Content-Type": "application/json"},
    )
    assert bad_json.status_code == 400

    too_long = client.post(
        f"/api/playlists/{playlist_id}/duplicate",
        json={"name": "长" * 81},
        headers=HEADERS,
    )
    assert too_long.status_code == 400


def test_duplicate_copies_fields_repeated_media_and_stays_isolated(client):
    login(client)
    _make_media("m1", 1, "image")
    _make_media("m2", 2, "video")
    source_id = _create_playlist(
        client,
        "春节专题",
        enabled=True,
        exclusive=True,
        priority=15,
        start_date="2026-12-20",
        end_date="2027-01-05",
        screen_ids=["main"],
    )
    i1 = _add_item(
        client,
        source_id,
        "m1",
        duration_sec=12,
        start_date="2026-12-25",
        end_date="2027-01-02",
        window_start="09:00",
        window_end="18:00",
        weekdays=[0, 2, 4],
    )
    i2 = _add_item(client, source_id, "m2", weekdays=[1, 3, 5])
    i3 = _add_item(
        client,
        source_id,
        "m1",
        duration_sec=25,
        window_start="19:00",
        window_end="22:00",
        weekdays=[5, 6],
    )

    moment = datetime(2026, 12, 28, 10, 0, tzinfo=get_settings().tz)
    sync_before = build_sync("main", moment)
    assert sync_before is not None

    resp = client.post(f"/api/playlists/{source_id}/duplicate", json={}, headers=HEADERS)
    assert resp.status_code == 200, resp.text
    dup = resp.json()

    assert dup["id"] != source_id
    assert "副本" in dup["name"]
    assert len(dup["name"]) <= 80
    assert dup["enabled"] is False
    assert dup["screen_ids"] == []
    assert dup["exclusive"] is True
    assert dup["priority"] == 15
    assert dup["start_date"] == "2026-12-20"
    assert dup["end_date"] == "2027-01-05"
    assert dup["item_count"] == 3
    assert len(dup["items"]) == 3
    assert [item["media_id"] for item in dup["items"]] == ["m1", "m2", "m1"]
    assert {item["id"] for item in dup["items"]}.isdisjoint({i1["id"], i2["id"], i3["id"]})
    assert len({item["id"] for item in dup["items"]}) == 3
    assert all(item["playlist_id"] == dup["id"] for item in dup["items"])
    assert dup["items"][0]["duration_sec"] == 12
    assert dup["items"][0]["start_date"] == "2026-12-25"
    assert dup["items"][0]["end_date"] == "2027-01-02"
    assert dup["items"][0]["window_start"] == "09:00"
    assert dup["items"][0]["window_end"] == "18:00"
    assert dup["items"][0]["weekdays"] == [0, 2, 4]
    assert dup["items"][2]["duration_sec"] == 25
    assert dup["items"][2]["window_start"] == "19:00"
    assert dup["items"][2]["window_end"] == "22:00"
    assert dup["items"][2]["weekdays"] == [5, 6]

    sync_after = build_sync("main", moment)
    assert sync_after["revision"] == sync_before["revision"]
    assert sync_after["items"] == sync_before["items"]

    named = client.post(
        f"/api/playlists/{source_id}/duplicate",
        json={"name": "元旦草稿"},
        headers=HEADERS,
    )
    assert named.status_code == 200
    assert named.json()["name"] == "元旦草稿"

    long_id = _create_playlist(client, "测" * 80)
    long_dup = client.post(f"/api/playlists/{long_id}/duplicate", json={}, headers=HEADERS)
    assert long_dup.status_code == 200
    assert "副本" in long_dup.json()["name"]
    assert len(long_dup.json()["name"]) <= 80

    del_item = client.delete(f"/api/items/{dup['items'][0]['id']}", headers=HEADERS)
    assert del_item.status_code == 200
    del_dup = client.delete(f"/api/playlists/{dup['id']}", headers=HEADERS)
    assert del_dup.status_code == 200

    source_after = client.get(f"/api/playlists/{source_id}").json()
    assert len(source_after["items"]) == 3
    assert [item["id"] for item in source_after["items"]] == [i1["id"], i2["id"], i3["id"]]
    assert build_sync("main", moment)["revision"] == sync_before["revision"]


def test_duplicate_rolls_back_atomically_on_write_failure(client):
    login(client)
    _make_media("tx-m1", 10)
    source_id = _create_playlist(client, "事务测试")
    _add_item(client, source_id, "tx-m1")
    before_count = len(repo.list_playlists())

    with db.connect() as conn:
        conn.execute(
            f"""CREATE TRIGGER abort_dup_items BEFORE INSERT ON playlist_items
               WHEN NEW.playlist_id != '{source_id}'
               BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"""
        )
    try:
        with pytest.raises(sqlite3.IntegrityError):
            repo.duplicate_playlist(source_id)
    finally:
        with db.connect() as conn:
            conn.execute("DROP TRIGGER IF EXISTS abort_dup_items")

    assert len(repo.list_playlists()) == before_count


def test_preview_auth_validation_and_9999_boundary(client):
    unauth = client.get("/api/screens/main/preview?at=2027-01-01T00:00")
    assert unauth.status_code == 401

    login(client)
    assert client.get("/api/screens/no-such-screen/preview?at=2027-01-01T00:00").status_code == 404

    for bad in [
        "",
        "2027-01-01",
        "2027-01-01 00:00",
        "2027-01-01T00:00:00",
        "2027-01-01T00:00Z",
        "2027-02-29T10:00",
        "2027-04-31T10:00",
        "2027-01-01T24:00",
    ]:
        resp = client.get("/api/screens/main/preview", params={"at": bad})
        assert resp.status_code == 400, bad
    assert client.get("/api/screens/main/preview").status_code == 400

    _make_media("m-edge", 20)
    pid = _create_playlist(client, "边界排期", enabled=True, screen_ids=["main"])
    _add_item(client, pid, "m-edge")

    edge = client.get("/api/screens/main/preview?at=9999-12-31T23:59")
    assert edge.status_code == 200, edge.text
    data = edge.json()
    assert set(data.keys()) == PREVIEW_KEYS
    assert data["at"] == "9999-12-31T23:59"
    assert data["mode"] == "play"
    assert data["source"] == "schedule"
    assert len(data["items"]) == 1
    assert set(data["items"][0].keys()) == PREVIEW_ITEM_KEYS

    sync_edge = build_sync("main", datetime(9999, 12, 31, 23, 59, tzinfo=get_settings().tz))
    assert sync_edge is not None
    assert len(sync_edge["items"]) == 1


def test_preview_cross_year_fallback_windows_and_same_name_overlap(client):
    login(client)
    for idx in range(1, 8):
        _make_media(f"pm-{idx}", idx, "video" if idx == 2 else "image")

    normal_id = _create_playlist(client, "日常轮播", enabled=True, priority=0, screen_ids=["main"])
    normal_all = _add_item(client, normal_id, "pm-1")
    normal_day = _add_item(client, normal_id, "pm-2", window_start="09:00", window_end="18:00")

    nye_id = _create_playlist(
        client,
        "跨年专场",
        enabled=True,
        exclusive=True,
        priority=10,
        start_date="2026-12-31",
        end_date="2026-12-31",
        screen_ids=["main"],
    )
    nye_item = _add_item(client, nye_id, "pm-3")

    _create_playlist(
        client,
        "空专题",
        enabled=True,
        exclusive=True,
        priority=20,
        start_date="2027-01-01",
        end_date="2027-01-02",
        screen_ids=["main"],
    )
    night_excl_id = _create_playlist(
        client,
        "夜间专题",
        enabled=True,
        exclusive=True,
        priority=15,
        start_date="2027-01-01",
        end_date="2027-01-02",
        screen_ids=["main"],
    )
    night_item = _add_item(client, night_excl_id, "pm-4", window_start="22:00", window_end="02:00")

    nye = client.get("/api/screens/main/preview?at=2026-12-31T23:59").json()
    assert nye["mode"] == "play"
    assert nye["overlap"] is False
    assert [i["item_id"] for i in nye["items"]] == [nye_item["id"]]
    assert [i["item_id"] for i in nye["covered"]] == [normal_all["id"]]

    new_year = client.get("/api/screens/main/preview?at=2027-01-01T08:59").json()
    assert [i["item_id"] for i in new_year["items"]] == [normal_all["id"]]
    assert new_year["covered"] == []
    assert new_year["overlap"] is False

    at_0900 = client.get("/api/screens/main/preview?at=2027-01-01T09:00").json()
    assert [i["item_id"] for i in at_0900["items"]] == [normal_all["id"], normal_day["id"]]

    at_1800 = client.get("/api/screens/main/preview?at=2027-01-01T18:00").json()
    assert [i["item_id"] for i in at_1800["items"]] == [normal_all["id"]]

    at_0159 = client.get("/api/screens/main/preview?at=2027-01-02T01:59").json()
    assert [i["item_id"] for i in at_0159["items"]] == [night_item["id"]]
    assert [i["item_id"] for i in at_0159["covered"]] == [normal_all["id"]]

    at_0200 = client.get("/api/screens/main/preview?at=2027-01-02T02:00").json()
    assert [i["item_id"] for i in at_0200["items"]] == [normal_all["id"]]
    assert at_0200["covered"] == []

    excl_a = _create_playlist(
        client,
        "同名独占",
        enabled=True,
        exclusive=True,
        priority=30,
        start_date="2027-01-05",
        end_date="2027-01-06",
        screen_ids=["main"],
    )
    a1 = _add_item(client, excl_a, "pm-5")
    a2 = _add_item(client, excl_a, "pm-7")
    excl_b = _create_playlist(
        client,
        "同名独占",
        enabled=True,
        exclusive=True,
        priority=20,
        start_date="2027-01-05",
        end_date="2027-01-05",
        screen_ids=["main"],
    )
    b1 = _add_item(client, excl_b, "pm-6")

    overlapped = client.get("/api/screens/main/preview?at=2027-01-05T12:00").json()
    assert overlapped["overlap"] is True
    assert [i["item_id"] for i in overlapped["items"]] == [a1["id"], a2["id"], b1["id"]]
    assert {i["playlist_id"] for i in overlapped["items"]} == {excl_a, excl_b}
    assert {i["playlist_name"] for i in overlapped["items"]} == {"同名独占"}
    assert [i["item_id"] for i in overlapped["covered"]] == [normal_all["id"], normal_day["id"]]

    sync_same = build_sync("main", datetime(2027, 1, 5, 12, 0, tzinfo=get_settings().tz))
    assert [i["item_id"] for i in sync_same["items"] if i["active"]] == [a1["id"], a2["id"], b1["id"]]

    single_excl = client.get("/api/screens/main/preview?at=2027-01-06T12:00").json()
    assert single_excl["overlap"] is False
    assert [i["item_id"] for i in single_excl["items"]] == [a1["id"], a2["id"]]
    assert [i["item_id"] for i in single_excl["covered"]] == [normal_all["id"], normal_day["id"]]


def test_preview_blackout_empty_and_strict_readonly(client):
    login(client)
    empty = client.get("/api/screens/main/preview?at=2027-01-01T12:00")
    assert empty.status_code == 200
    empty_data = empty.json()
    assert set(empty_data.keys()) == PREVIEW_KEYS
    assert empty_data["mode"] == "play"
    assert empty_data["items"] == []
    assert empty_data["covered"] == []
    assert empty_data["overlap"] is False
    assert empty_data["reason"]

    repo.update_screen(
        "main",
        {
            "name": "大厅主屏",
            "tv_ip": "192.0.2.10",
            "mac": "02:00:00:00:00:01",
            "adb_port": 5555,
            "wol_enabled": True,
            "adb_sleep_enabled": True,
            "adb_wake_enabled": True,
            "blackout_enabled": True,
            "notes": "内部敏感备注",
        },
    )
    repo.replace_schedules(
        "main",
        [{"weekday": 4, "on_time": "08:00", "off_time": "22:00", "enabled": True}],
    )
    _make_media("m-blk", 30)
    pid = _create_playlist(client, "常播排期", enabled=True, screen_ids=["main"])
    _add_item(client, pid, "m-blk")
    repo.enqueue_command("main", "refresh")

    screen_before = repo.get_screen("main")
    with db.connect() as conn:
        before_open_cmds = conn.execute(
            "SELECT COUNT(*) AS c FROM commands WHERE consumed_at IS NULL"
        ).fetchone()["c"]
        before_logs = conn.execute("SELECT COUNT(*) AS c FROM power_logs").fetchone()["c"]
        before_events = conn.execute("SELECT COUNT(*) AS c FROM power_events").fetchone()["c"]
        before_beats = conn.execute("SELECT COUNT(*) AS c FROM heartbeats").fetchone()["c"]

    sched_blackout = client.get("/api/screens/main/preview?at=2027-01-01T07:59")
    assert sched_blackout.status_code == 200
    sb = sched_blackout.json()
    assert set(sb.keys()) == PREVIEW_KEYS
    assert sb["screen_name"] == "大厅主屏"
    assert sb["mode"] == "blackout"
    assert sb["source"] == "schedule"
    assert sb["items"] == []
    assert sb["covered"] == []
    assert sb["overlap"] is False
    assert sb["reason"]
    for secret in ("192.0.2.10", "02:00:00:00:00:01", "内部敏感备注", "refresh"):
        assert secret not in sched_blackout.text

    at_on = client.get("/api/screens/main/preview?at=2027-01-01T08:00").json()
    assert at_on["mode"] == "play"
    assert at_on["source"] == "schedule"
    assert len(at_on["items"]) == 1

    at_off = client.get("/api/screens/main/preview?at=2027-01-01T22:00").json()
    assert at_off["mode"] == "blackout"
    assert at_off["source"] == "schedule"
    assert at_off["items"] == []

    with db.connect() as conn:
        after_open_cmds = conn.execute(
            "SELECT COUNT(*) AS c FROM commands WHERE consumed_at IS NULL"
        ).fetchone()["c"]
        after_logs = conn.execute("SELECT COUNT(*) AS c FROM power_logs").fetchone()["c"]
        after_events = conn.execute("SELECT COUNT(*) AS c FROM power_events").fetchone()["c"]
        after_beats = conn.execute("SELECT COUNT(*) AS c FROM heartbeats").fetchone()["c"]
    assert after_open_cmds == before_open_cmds == 1
    assert after_logs == before_logs
    assert after_events == before_events
    assert after_beats == before_beats
    assert repo.get_screen("main")["updated_at"] == screen_before["updated_at"]

    repo.set_override("main", "blackout")
    temp_blackout = client.get("/api/screens/main/preview?at=2027-01-01T12:00").json()
    assert temp_blackout["mode"] == "blackout"
    assert temp_blackout["source"] == "override"
    assert temp_blackout["items"] == []
    assert temp_blackout["covered"] == []
    assert temp_blackout["overlap"] is False

    repo.set_override("main", "play")
    temp_play = client.get("/api/screens/main/preview?at=2027-01-01T22:00").json()
    assert temp_play["mode"] == "play"
    assert temp_play["source"] == "override"
    assert len(temp_play["items"]) == 1

    repo.clear_override("main")
    repo.update_screen(
        "main",
        {
            "name": "大厅主屏",
            "tv_ip": "192.0.2.10",
            "mac": "02:00:00:00:00:01",
            "adb_port": 5555,
            "wol_enabled": True,
            "adb_sleep_enabled": True,
            "adb_wake_enabled": True,
            "blackout_enabled": False,
            "notes": "",
        },
    )
    no_blk = client.get("/api/screens/main/preview?at=2027-01-01T22:00").json()
    assert no_blk["mode"] == "play"
    assert no_blk["source"] == "schedule_no_blackout"
    assert len(no_blk["items"]) == 1
