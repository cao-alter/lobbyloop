import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.helpers import ADMIN_PASSWORD, TV_HEADERS

FAKE_ADB = Path(__file__).parent / "fake_adb.py"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    # TV tests must not contact devices on the developer's network.
    monkeypatch.setattr("app.adb_client.ping_host", lambda ip: (False, "offline"))
    monkeypatch.setattr("app.adb_client.tcp_open", lambda *args, **kwargs: False)
    monkeypatch.setattr("app.mitv.http_get", lambda *args, **kwargs: (0, "offline"))
    monkeypatch.setattr("app.wol.send_magic_packet", lambda *args, **kwargs: "simulated")
    monkeypatch.setenv("ADMIN_PASSWORD", ADMIN_PASSWORD)
    monkeypatch.setenv("SESSION_COOKIE_SECURE", "false")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    monkeypatch.setenv("DB_PATH", str(tmp_path / "signage.db"))
    monkeypatch.setenv("SCHEDULER_ENABLED", "0")
    monkeypatch.setenv("TZ", "Asia/Shanghai")
    monkeypatch.setenv("TV_API_TOKEN", TV_HEADERS["X-TV-Token"])
    monkeypatch.setenv("ADB_PATH", str(FAKE_ADB))
    monkeypatch.setenv("ADB_CONFIRM_ATTEMPTS", "1")
    monkeypatch.setenv("ADB_CONFIRM_DELAY", "0")
    monkeypatch.setenv("POWER_ASYNC", "0")
    monkeypatch.setenv("ADB_FAKE_STATE", str(tmp_path / "adb-state"))
    monkeypatch.setenv("ADB_LOG", str(tmp_path / "adb.log"))
    monkeypatch.setenv("POWER_GRACE_SEC", "120")
    monkeypatch.setenv("MITV_ATTEMPTS", "1")
    monkeypatch.setenv("MITV_DELAY", "0")
    os.chmod(FAKE_ADB, 0o755)
    from app.main import create_app

    with TestClient(create_app()) as test_client:
        yield test_client
