import sqlite3

import pytest

from app import db, repo
from tests.helpers import HEADERS, login


def _make_media(media_id: str, index: int = 0) -> dict:
    return repo.insert_media(
        {
            "id": media_id,
            "original_name": f"sample-{index:03d}.jpg",
            "ext": ".jpg",
            "mime": "image/jpeg",
            "kind": "image",
            "size_bytes": 1024 + index,
            "width": 1920,
            "height": 1080,
            "duration_ms": None,
            "sha256": f"{index:064x}",
        }
    )


def _create_playlist(client, name: str = "批量测试排期") -> str:
    response = client.post("/api/playlists", json={"name": name}, headers=HEADERS)
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_batch_add_requires_auth_and_header(client):
    playlist_id = repo.create_playlist("鉴权排期")["id"]
    _make_media("auth-m1", 1)

    unauth = client.post(
        f"/api/playlists/{playlist_id}/items/batch",
        json={"media_ids": ["auth-m1"]},
        headers=HEADERS,
    )
    assert unauth.status_code == 401

    login(client)
    no_header = client.post(
        f"/api/playlists/{playlist_id}/items/batch",
        json={"media_ids": ["auth-m1"]},
    )
    assert no_header.status_code == 403

    before = client.get(f"/api/playlists/{playlist_id}", headers=HEADERS)
    assert before.status_code == 200
    assert before.json()["items"] == []

    allowed = client.post(
        f"/api/playlists/{playlist_id}/items/batch",
        json={"media_ids": ["auth-m1"]},
        headers=HEADERS,
    )
    assert allowed.status_code == 200, allowed.text
    assert [item["media_id"] for item in allowed.json()["items"]] == ["auth-m1"]


def test_batch_add_48_items_preserves_order_and_defaults(client):
    login(client)
    playlist_id = _create_playlist(client, "48项排期")

    _make_media("seed-000", 0)
    seed_resp = client.post(
        f"/api/playlists/{playlist_id}/items",
        json={"media_id": "seed-000"},
        headers=HEADERS,
    )
    assert seed_resp.status_code == 200, seed_resp.text
    seed_item = seed_resp.json()

    created_ids = []
    for index in range(1, 49):
        media_id = f"media-{index:02d}"
        _make_media(media_id, index)
        created_ids.append(media_id)

    ordered_ids = created_ids[24:] + list(reversed(created_ids[:24]))
    assert len(ordered_ids) == 48

    response = client.post(
        f"/api/playlists/{playlist_id}/items/batch",
        json={"media_ids": ordered_ids},
        headers=HEADERS,
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["id"] == playlist_id
    assert body["item_count"] == 49
    assert len(body["items"]) == 49
    assert [item["media_id"] for item in body["items"]] == ["seed-000", *ordered_ids]
    assert [item["sort_order"] for item in body["items"]] == list(range(49))

    for item in body["items"][1:]:
        assert item["duration_sec"] == seed_item["duration_sec"] is None
        assert item["start_date"] == seed_item["start_date"] is None
        assert item["end_date"] == seed_item["end_date"] is None
        assert item["window_start"] == seed_item["window_start"] is None
        assert item["window_end"] == seed_item["window_end"] is None
        assert item["weekdays"] == seed_item["weekdays"] == [0, 1, 2, 3, 4, 5, 6]
        assert item["thumb"] == f"/api/media/{item['media_id']}/thumb"

    fetched = client.get(f"/api/playlists/{playlist_id}", headers=HEADERS)
    assert fetched.status_code == 200
    assert fetched.json() == body


def test_batch_add_allows_readding_media_across_operations(client):
    login(client)
    playlist_id = _create_playlist(client, "跨次重复素材排期")
    for idx, media_id in enumerate(["m1", "m2", "m3"], start=1):
        _make_media(media_id, idx)

    first = client.post(
        f"/api/playlists/{playlist_id}/items/batch",
        json={"media_ids": ["m1", "m2"]},
        headers=HEADERS,
    )
    assert first.status_code == 200, first.text
    assert [item["media_id"] for item in first.json()["items"]] == ["m1", "m2"]

    second = client.post(
        f"/api/playlists/{playlist_id}/items/batch",
        json={"media_ids": ["m2", "m3", "m1"]},
        headers=HEADERS,
    )
    assert second.status_code == 200, second.text
    body = second.json()
    assert body["item_count"] == 5
    assert [item["media_id"] for item in body["items"]] == ["m1", "m2", "m2", "m3", "m1"]
    assert [item["sort_order"] for item in body["items"]] == [0, 1, 2, 3, 4]
    assert len({item["id"] for item in body["items"]}) == 5


def test_batch_add_rejects_duplicate_and_missing_media_atomically(client):
    login(client)
    playlist_id = _create_playlist(client, "重复与缺失校验排期")
    for idx, media_id in enumerate(["m0", "m1", "m2"], start=1):
        _make_media(media_id, idx)

    seed = client.post(
        f"/api/playlists/{playlist_id}/items",
        json={"media_id": "m0"},
        headers=HEADERS,
    )
    assert seed.status_code == 200

    dup = client.post(
        f"/api/playlists/{playlist_id}/items/batch",
        json={"media_ids": ["m1", "m2", "m1"]},
        headers=HEADERS,
    )
    assert dup.status_code == 400

    missing = client.post(
        f"/api/playlists/{playlist_id}/items/batch",
        json={"media_ids": ["m1", "does-not-exist", "m2"]},
        headers=HEADERS,
    )
    assert missing.status_code == 400

    detail = client.get(f"/api/playlists/{playlist_id}", headers=HEADERS)
    assert detail.status_code == 200
    assert detail.json()["item_count"] == 1
    assert [item["media_id"] for item in detail.json()["items"]] == ["m0"]


def test_batch_add_validates_payload_and_missing_playlist(client):
    login(client)
    playlist_id = _create_playlist(client, "格式校验排期")
    _make_media("m1", 1)

    bad_payloads = [
        {},
        {"media_ids": []},
        {"media_ids": "m1"},
        {"media_ids": ["m1", 123]},
        {"media_ids": ["m1", None]},
        {"media_ids": ["m1", "   "]},
    ]
    for payload in bad_payloads:
        resp = client.post(
            f"/api/playlists/{playlist_id}/items/batch",
            json=payload,
            headers=HEADERS,
        )
        assert resp.status_code == 400, (payload, resp.text)

    not_found = client.post(
        "/api/playlists/no-such-playlist/items/batch",
        json={"media_ids": ["m1"]},
        headers=HEADERS,
    )
    assert not_found.status_code == 404

    detail = client.get(f"/api/playlists/{playlist_id}", headers=HEADERS)
    assert detail.status_code == 200
    assert detail.json()["items"] == []


def test_batch_add_rolls_back_single_transaction_on_db_error(client):
    login(client)
    playlist_id = _create_playlist(client, "事务回滚排期")
    for idx, media_id in enumerate(["m0", "m1", "m2", "m3"], start=1):
        _make_media(media_id, idx)

    repo.add_items(playlist_id, ["m0"])

    with db.connect() as conn:
        conn.execute(
            """CREATE TRIGGER fail_batch_midway
               BEFORE INSERT ON playlist_items
               WHEN (SELECT COUNT(*) FROM playlist_items WHERE playlist_id = NEW.playlist_id) >= 2
               BEGIN
                   SELECT RAISE(ABORT, 'simulated mid-batch failure');
               END"""
        )

    try:
        with pytest.raises(sqlite3.IntegrityError):
            repo.add_items(playlist_id, ["m1", "m2", "m3"])
    finally:
        with db.connect() as conn:
            conn.execute("DROP TRIGGER IF EXISTS fail_batch_midway")

    playlist = repo.get_playlist(playlist_id)
    assert playlist is not None
    assert [item["media_id"] for item in playlist["items"]] == ["m0"]
