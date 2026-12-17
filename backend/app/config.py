"""Environment-backed settings. Read on each call so tests can change env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

WEAK_PASSWORDS = {
    "changeme",
    "change-me-please",
    "lobbyloop",
    "password",
    "admin",
    "12345678",
}


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    admin_password: str
    data_dir: Path
    media_dir: Path
    db_path: Path
    timezone_name: str
    tz: ZoneInfo
    host: str
    port: int
    tv_api_token: str
    max_upload_mb: int
    scheduler_enabled: bool
    scheduler_interval_sec: int
    power_grace_sec: int
    session_days: int
    session_cookie_secure: bool
    adb_path: str
    adb_confirm_attempts: int
    adb_confirm_delay: float
    prefetch_days: int
    default_image_duration: int
    heartbeat_online_sec: int

    def password_warning(self) -> str | None:
        password = self.admin_password.strip()
        if password.casefold() in WEAK_PASSWORDS:
            return "请更换示例密码。"
        if len(password) < 15:
            return "管理密码至少需要 15 个字符。"
        return None

    def validate_credentials(self) -> None:
        warning = self.password_warning()
        if warning:
            raise ValueError(f"ADMIN_PASSWORD: {warning}")
        if not self.tv_api_token:
            raise ValueError("TV_API_TOKEN is required")
        if not self.tv_api_token.isascii() or not self.tv_api_token.isprintable():
            raise ValueError("TV_API_TOKEN must use printable ASCII characters for the player header")
        if len(self.tv_api_token) < 16 or len(set(self.tv_api_token)) == 1:
            raise ValueError("TV_API_TOKEN needs at least 16 characters and cannot repeat only one character")
        if self.tv_api_token == self.admin_password.strip():
            raise ValueError("TV_API_TOKEN and ADMIN_PASSWORD must be different")


def get_settings() -> Settings:
    data_dir = Path(os.environ.get("DATA_DIR", "./data"))
    media_dir = Path(os.environ.get("MEDIA_DIR", str(data_dir / "media")))
    db_path = Path(os.environ.get("DB_PATH", str(data_dir / "signage.db")))
    tz_name = os.environ.get("TZ", "Asia/Shanghai") or "Asia/Shanghai"
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz_name = "Asia/Shanghai"
        tz = ZoneInfo(tz_name)
    delay_raw = os.environ.get("ADB_CONFIRM_DELAY", "0.8")
    try:
        delay = float(delay_raw)
    except ValueError:
        delay = 0.8
    return Settings(
        admin_password=os.environ.get("ADMIN_PASSWORD", ""),
        data_dir=data_dir,
        media_dir=media_dir,
        db_path=db_path,
        timezone_name=tz_name,
        tz=tz,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=_int("PORT", 8780),
        tv_api_token=os.environ.get("TV_API_TOKEN", "").strip(),
        max_upload_mb=_int("MAX_UPLOAD_MB", 512),
        scheduler_enabled=_bool("SCHEDULER_ENABLED", True),
        scheduler_interval_sec=max(5, _int("SCHEDULER_INTERVAL_SEC", 30)),
        power_grace_sec=max(0, _int("POWER_GRACE_SEC", 120)),
        session_days=max(1, _int("SESSION_DAYS", 14)),
        session_cookie_secure=_bool("SESSION_COOKIE_SECURE", False),
        adb_path=os.environ.get("ADB_PATH", "adb"),
        adb_confirm_attempts=max(1, _int("ADB_CONFIRM_ATTEMPTS", 3)),
        adb_confirm_delay=max(0.0, delay),
        prefetch_days=max(0, _int("PREFETCH_DAYS", 7)),
        default_image_duration=max(1, _int("DEFAULT_IMAGE_DURATION", 10)),
        heartbeat_online_sec=max(30, _int("HEARTBEAT_ONLINE_SEC", 120)),
    )
