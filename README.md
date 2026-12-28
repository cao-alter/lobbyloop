# LobbyLoop · 循环展播

[![Build and test](https://github.com/cao-alter/lobbyloop/actions/workflows/build.yml/badge.svg)](https://github.com/cao-alter/lobbyloop/actions/workflows/build.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-18775f)](LICENSE)

[中文使用指南](README.zh-CN.md) · [Latest source release](https://github.com/cao-alter/lobbyloop/releases/latest) · [Playback test](docs/playback.md) · [Roadmap](ROADMAP.md)

**Run a lobby display from a browser, even when the TV occasionally loses its connection.** LobbyLoop pairs a self-hosted dashboard with a Kotlin player for Android TV. Upload images and videos, assign them to screens, and schedule a special event without editing the daily rotation.

网页后台排期，Android TV 自动轮播。断网后，电视仍会按已同步的排期播放缓存素材。后台与播放器界面均为简体中文。

| Web dashboard · 素材库 | Android TV · 播放画面 |
| --- | --- |
| [![Media library with two sample slides](docs/dashboard.png)](docs/dashboard.png) | [![Open studio slide playing on the Android TV emulator](docs/open-studio.png)](docs/open-studio.png) |

The gallery playlist above uses two sample slides: [Open studio](docs/open-studio.png) and [Design talks](docs/design-talks.png). [View the schedule editor](docs/batch-mobile.png) or [see the offline restart test](docs/playback.md).

## How it works

```mermaid
flowchart LR
    Web[Browser dashboard] -->|Media and schedules| API[FastAPI]
    API <--> DB[(SQLite and media files)]
    API -->|Playlist and media| TV[Android TV]
    TV -->|Heartbeat| API
    TV <--> Cache[(Local cache)]
```

- **Normal operation:** each player requests its own playlist, downloads missing files, verifies their SHA-256 hashes and reports playback status. The dashboard shows the last heartbeat.
- **Special events:** an active exclusive playlist takes precedence. When its last eligible item expires, the daily rotation returns automatically.
- **Offline:** the TV evaluates the last synced schedule using the server's time zone. Cached files remain available after a restart. New uploads and remote commands need a connection.

The [server scheduler](backend/app/schedule.py) and [player policy](android/app/src/main/java/org/lobbyloop/player/PlaylistPolicy.kt) share the same date, weekday and time-window rules.

## Try it without a TV / 无电视试跑

Use Python 3.12, OpenSSL and a POSIX shell. Install FFmpeg and FFprobe for thumbnails and media metadata. Run this on a development machine with port `8780` available.

```sh
git clone https://github.com/cao-alter/lobbyloop.git
cd lobbyloop
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r backend/requirements-dev.txt
python -m pytest -q
export ADMIN_PASSWORD="$(openssl rand -hex 24)"
export TV_API_TOKEN="$(openssl rand -hex 24)"
export DATA_DIR="$(mktemp -d)"
HOST=127.0.0.1 PORT=8780 SCHEDULER_ENABLED=0 PYTHONPATH=backend python -m app &
server_pid=$!
```

Once Uvicorn reports that it is listening, run the smoke test **in the same shell**. This test writes to the default screen and requests a blackout and resume, so use only the disposable instance above.

```sh
BASE_URL=http://127.0.0.1:8780 python scripts/smoke.py
```

A successful run ends with `冒烟测试通过`. It exercises login, uploads, scheduling, a simulated TV download, a heartbeat and blackout acknowledgement. To view the dashboard, open `http://127.0.0.1:8780` and sign in using the generated `ADMIN_PASSWORD`. Run `kill "$server_pid"` when finished.

## Deploy the dashboard / 部署后台

1. From a checkout of this repository, copy `.env.example` to `.env`. Set `ADMIN_PASSWORD` and `TV_API_TOKEN` to **different** random strings. Run `openssl rand -hex 24` twice to generate them. Keep `.env` private.
2. For local access, leave `BIND_ADDRESS=127.0.0.1`. For TV access, set it to the server’s IP on a trusted LAN. Set `TZ` to the desired scheduling time zone.
3. Run `docker compose up --build --wait`. Visit `http://127.0.0.1:8780` for local mode, or use the configured address and port. Sign in with `ADMIN_PASSWORD`. The named volume `lobbyloop-data` holds the database, uploads and any ADB authorizations. `docker compose down` stops the service and preserves this volume.

**Before upgrading**, check both credentials, including for a direct Python launch. Startup requires an admin password of at least 15 characters (excluding leading and trailing whitespace) and a distinct player token of at least 16 printable ASCII characters after trimming. A single repeated character is rejected. Sign in again after this upgrade or a password change. Replace example passwords. If you rotate the token, update each player. Custom clients must use the `X-TV-Token` header. Keep credentials out of URLs and access logs.

Use HTTPS for remote access. HTTPS requests automatically get a Secure session cookie. If your HTTPS-only reverse proxy connects to the app over HTTP, set `SESSION_COOKIE_SECURE=true`. Leave it unset for local HTTP. Login limits use the existing SQLite database. After a 429 response, wait for the number of seconds in `Retry-After` before signing in again.

**First playlist:** open **素材库** (Media) and upload both sample images. In **播放排期** (Playlists), create a playlist, check **启用** (Enabled) and **默认屏幕** (`main`), then select **保存排期** (Save). Select both images in **加入素材**, then click **加入排期** once. Set **图片时长** to 3 and apply it to both images. Leave dates and time windows empty for all-day playback.

**Editing larger playlists.** [Search the media library](docs/batch-picker.png) and select all matches without losing earlier picks. Append items in selection order or natural filename order (1, 2, 10). A missing file rejects the entire batch. Filtering the playlist only changes which rows are visible. Applying a duration updates every image in this playlist and leaves videos unchanged. [Expand a row](docs/batch-position.png) to edit its playback window or move it to an absolute position in the full list. The loop estimate assumes all items play once, regardless of scheduling rules.

**Draft copies.** In playlist details, select [**复制为草稿**](docs/draft-copy.png) to clone saved settings and items. The draft gets an editable `副本` name (80 characters max), reuses media in order and keeps schedule, duration, exclusive and priority rules. It starts disabled with empty screen bindings, keeping originals and live playback intact until you enable it, bind screens and save.

**Time preview.** On **屏幕管理** (Screens), open [**指定时间预览**](docs/time-preview.png) and choose a screen, date and minute in the server `TZ` time zone. Results show eligible items, normal items covered by exclusive playlists, blackout reasons and exclusive overlap flags. Preview is strictly read-only and predicts the schedule from saved rules alone, keeping data, commands and system time intact.

## Android TV

Use JDK 17, Android SDK Platform 35 and Build Tools 35.0.0. Set `ANDROID_HOME`, then:

```sh
cd android
./gradlew testDebugUnitTest assembleDebug
```

Install `app/build/outputs/apk/debug/app-debug.apk` on a test TV (Android 7.0+). The application ID is `org.lobbyloop.player`. Debug builds use the developer’s local signing key. Release builds are unsigned; keep private signing material outside this repository.

On the TV, enter the server URL including the port, screen ID `main`, and `TV_API_TOKEN`. Select **测试连接** (Test connection), then **保存并返回** (Save and return). Press Menu or press Up five times in quick succession to reopen settings.

For an Android TV emulator, run `adb reverse tcp:8780 tcp:8780` with the emulator as the only connected device. Enter `http://127.0.0.1:8780` in the player. A physical TV on the LAN needs the server’s actual address instead.

To test offline playback, schedule two images for three seconds each. Wait for both to appear, then disconnect the player from the server. Both images should keep alternating. The offline banner should disappear after eight seconds, even when a slide changes. Reconnect and check that the next successful sync updates the dashboard heartbeat. See [the playback checks](docs/playback.md).

Blackout hides content but may leave the panel powered. Hardware sleep and wake depend on the TV firmware, network and optional ADB, Wake-on-LAN or Xiaomi LAN support. Basic playback does not require remote power control.

## Project status

The [1.2.2 source release](CHANGELOG.md) passed 26 backend tests, eight player policy tests, the Android debug build and a fresh Docker Compose smoke test. [CI results](https://github.com/cao-alter/lobbyloop/actions/runs/49757514208) and the separate [Android TV 14 emulator check](docs/playback.md) cover different parts of the system.

[Contributing](CONTRIBUTING.md) · [Report a bug](https://github.com/cao-alter/lobbyloop/issues/new/choose) · [Report a security concern privately](SECURITY.md)

## Acknowledgements

Special thanks to [@StanS666](https://github.com/StanS666) for proposing and implementing stronger sign-in protection and player authentication in [#1](https://github.com/cao-alter/lobbyloop/pull/1), and for redesigning the dashboard for desktop and mobile in [#2](https://github.com/cao-alter/lobbyloop/pull/2). His media search, filters and previews make it easier to find the right file before scheduling it.

## License

[MIT](LICENSE) © 2026 cao-alter. See [third-party components](THIRD_PARTY.md) for dependency and distribution notes.
