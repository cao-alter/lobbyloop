# Changelog

## Unreleased

- [@StanS666](https://github.com/StanS666) proposed and implemented shared login limits, HTTPS session cookie protection and header-based player authentication in [#1](https://github.com/cao-alter/lobbyloop/pull/1). He also contributed the mobile dashboard, dark mode, media search, filters and previews in [#2](https://github.com/cao-alter/lobbyloop/pull/2).
- Follow-up fixes cancel delete confirmations on navigation, name the selected screen or playlist, and prevent slow responses from overwriting the current page.
- Every item in the schedule editor gets a **置顶** button next to 上移 / 下移. It moves the item to the front with a single call to the existing reorder endpoint, leaves the other items in their order, and is disabled on the first item.
- Saving a playlist item updates just that row. Unsaved edits stay with their items across sorting, failed saves and sign-in prompts. Leaving the editor warns before discarding changes.
- The media library now reports batch totals and continues past invalid files. Retry or replace just the failed files. Authentication, network and server errors pause the queue until you resume it. Drafts and queued files stay in the current tab only.
- Search and select multiple media files, then append them in selection or natural filename order in a single transaction. The original single-item endpoint is still available.
- The compact playlist editor supports search, absolute positions, a loop estimate and one update for all image durations. Video durations and playback windows stay unchanged.
- Playlist details add [**复制为草稿**](docs/draft-copy.png) (`POST /api/playlists/{playlist_id}/duplicate`) to clone saved settings, items and rules with new IDs. Drafts get editable `副本` names and start disabled with empty screen bindings.
- The screens page adds [**指定时间预览**](docs/time-preview.png) (`GET /api/screens/{screen_id}/preview`) for read-only minute-precision schedule prediction in the `TZ` time zone. It reports eligible and covered items, blackout reasons and exclusive overlap flags.
- **Upgrade:** check the [credential requirements](README.md#deploy-the-dashboard--部署后台) before restarting. Use different random values for the admin password (15+ characters) and player token (16+ printable ASCII characters). Update players if the token changes. Custom players must send `X-TV-Token`. Sign in again after upgrading or changing the password.

## [1.2.2](https://github.com/cao-alter/lobbyloop/releases/tag/v1.2.2) · 2026-12-16

First public source release of LobbyLoop.

- Schedule image and video playlists by screen, date, weekday and time window. An eligible exclusive playlist temporarily takes over the daily rotation.
- The Android TV player caches media, checks file hashes, and calculates playback windows locally while disconnected.
- Saving connection settings starts a sync immediately. Slide changes no longer interfere with the offline notice timer.
- The FastAPI dashboard accepts UTF-8 admin passwords. Docker Compose keeps uploads and SQLite data in a named volume.

**Verification:** [automated build and tests](https://github.com/cao-alter/lobbyloop/actions/runs/49757514208) and [Android TV 14 offline playback exercise](docs/playback.md). Physical power management varies by device.
