# Contributing to LobbyLoop

Issues and pull requests are welcome in English or Chinese. 欢迎用中文提交问题或改进建议。

## Report a playback problem

Use the [issue forms](https://github.com/cao-alter/lobbyloop/issues/new/choose). Include the player and server versions, whether the screen is physical or emulated, the time zone, and what you expected to play. For a scheduling problem, use a small example with a date, time window and weekday. For connection problems, note the last successful sync and what changed after reconnection.

Use sample media. Remove addresses, tokens, customer information, screen identifiers and private logs. For security concerns, use [private reporting](SECURITY.md).

## Make a change

1. Fork the repository and create a focused branch. Include a short description of the behavior before and after the change.
2. Run the checks for the parts you changed. For scheduling changes, compare the Python and Kotlin rules at the same time boundary. For UI changes, include a screenshot with sample data.
3. In the pull request, list the checks you ran and distinguish emulator results from physical TV tests.

### Backend and dashboard

From the root, use Python 3.12 with FFmpeg and FFprobe available. The web interface is served directly from `backend/app/static/`.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r backend/requirements-dev.txt
python -m pytest -q
node --check backend/app/static/app.js
node --test tests/dashboard.test.cjs
```

The dashboard checks need Node.js 20 or newer. For a disposable end-to-end test, follow the [quick start](README.md#try-it-without-a-tv--无电视试跑). The smoke test changes the `main` screen; use an isolated test instance.

### Android TV

With JDK 17 and Android SDK 35 configured:

```sh
cd android
./gradlew testDebugUnitTest assembleDebug
```

For cache, sync or slideshow changes, also run the [two-slide playback exercise](docs/playback.md). Do not include signing keys, binaries or production data in the pull request.
