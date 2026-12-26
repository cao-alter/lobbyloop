from app import repo
from tests.helpers import HEADERS, login


def make_playlist():
    media_ids = []
    for index in range(48):
        video = index >= 46
        media_id = f"media-{index}"
        ext = ".mp4" if video else ".jpg"
        repo.insert_media({
            "id": media_id, "original_name": media_id + ext, "ext": ext,
            "kind": "video" if video else "image",
            "mime": "video/mp4" if video else "image/jpeg",
            "size_bytes": 512, "sha256": f"{index:064x}",
        })
        media_ids.append(media_id)
    return repo.add_items(repo.create_playlist("日常轮播")["id"], media_ids)


def test_batch_duration_only_changes_images_in_this_playlist(client):
    login(client)
    playlist = make_playlist()
    playlist_id = playlist["id"]
    items = playlist["items"]
    topic = repo.create_playlist("专题")["id"]
    repo.add_item(topic, items[0]["media_id"], {"duration_sec": 12})
    repo.update_item(items[0]["id"], {"weekdays": "1,3", "start_date": "2026-12-01"})
    repo.update_item(items[-1]["id"], {"duration_sec": 20})
    before = repo.get_playlist(playlist_id)["items"]
    ids = [row["id"] for row in items[:46]]
    result = client.put(
        f"/api/playlists/{playlist_id}/image-duration",
        json={"item_ids": ids, "duration_sec": 8}, headers=HEADERS,
    )
    assert result.status_code == 200, result.text
    assert [row["duration_sec"] for row in result.json()["items"]] == [8] * 46 + [None, 20]
    after = repo.get_playlist(playlist_id)["items"]
    assert after == [dict(row, duration_sec=8) for row in before[:46]] + before[46:]
    assert repo.get_playlist(topic)["items"][0]["duration_sec"] == 12


def test_duration_requires_auth_and_an_exact_image_set(client):
    playlist = make_playlist()
    url = f"/api/playlists/{playlist['id']}/image-duration"
    ids = [row["id"] for row in playlist["items"][:46]]
    body = {"item_ids": ids, "duration_sec": 8}
    assert client.put(url, json=body, headers=HEADERS).status_code == 401
    login(client)
    assert client.put(url, json=body).status_code == 403
    for value in [0, 3601, True, 1.5, None, "8"]:
        result = client.put(url, json=dict(body, duration_sec=value), headers=HEADERS)
        assert result.status_code == 400
    for bad in [[], None, [False], "all"]:
        result = client.put(url, json=dict(body, item_ids=bad), headers=HEADERS)
        assert result.status_code == 400
    video = playlist["items"][-1]["id"]
    for stale in [ids[1:], ids + [ids[0]], ids + [video], ids[:-1] + ["missing"]]:
        result = client.put(url, json=dict(body, item_ids=stale), headers=HEADERS)
        assert result.status_code == 409
    assert repo.get_playlist(playlist["id"])["items"] == playlist["items"]
