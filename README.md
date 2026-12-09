# ವಾಣಿ (Vaani)

An always-on **systemd background user service** and **FastAPI + SQLite WebUI** for controlling an Amazon Echo Dot via Home Assistant (`alexa_devices`) and Bluetooth audio (`PipeWire` / `PulseAudio`).

**Everything is configured and operated through the WebUI at `http://localhost:8169`**. The service starts automatically at boot, runs all schedulers and audio workers in-process, and shows live service health (`RUNNING`, `RESTARTING…`, `STOPPED/OFFLINE`) plus config-change restart prompts directly in the browser.

---

## Screenshots

### YouTube, Playlists, Queue & Tags
![Vaani YouTube, Playlists & Queue WebUI](docs/screenshots/youtube-queue.png)

### Local Audio Browser & Upload
![Vaani Local Files & Settings WebUI](docs/screenshots/local-files.png)

### Alexa Echo Control
![Vaani Alexa Echo Control WebUI](docs/screenshots/alexa-control.png)

---

## Quick Start

### Prerequisites
- Linux with `systemd --user`, `PipeWire` or `PulseAudio` (`pactl`, `pw-cat` or `paplay`), `bluetoothctl`, `ffmpeg`/`ffprobe`, and `yt-dlp`.
- Home Assistant instance with the **`alexa_devices`** integration configured and a Long-Lived Access Token.
- Amazon Echo paired via Bluetooth on the host (`bluetoothctl`).
- Python 3.11+ virtual environment at `.venv/` with `requirements.txt` installed:
  ```bash
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
  ```

### Configuration
1. Copy the example config and fill in your Home Assistant & Bluetooth details (or configure everything directly in the WebUI after starting the service):
   ```bash
   cp config.example.json config.json
   ```
   > **Security tip:** `config.json` is gitignored so your credentials stay local. You can also supply your Home Assistant token via the `HA_TOKEN` environment variable instead of storing it in `config.json`.

2. Update `home_assistant` (`url`, `device_id`, `announce_entity`, `speak_entity`, `media_player_entity`) and `audio.bluetooth` (`mac_address`, `device_name`) in `config.json` or under **Local Files & Settings** in the WebUI.

### Install & Manage the Systemd Service
`./vaani-ctl` installs and manages the `vaani.service` user unit (and automatically copies `config.example.json` to `config.json` if missing):

```bash
./vaani-ctl install     # Install ~/.config/systemd/user/vaani.service, enable linger + boot start, start now
./vaani-ctl status      # Show systemd unit status
./vaani-ctl start       # Start vaani.service
./vaani-ctl stop        # Stop vaani.service
./vaani-ctl restart     # Restart vaani.service
./vaani-ctl logs        # Show recent journal logs
./vaani-ctl logs -f     # Follow live journal logs
./vaani-ctl uninstall   # Stop, disable, and remove the unit file
```

> **Auto-Start on Boot (Before Login):** `./vaani-ctl install` enables systemd user lingering via `loginctl enable-linger $USER`. If your host requires elevated privileges for linger, run once:
> ```bash
> sudo loginctl enable-linger "$USER"
> ```

Once running, open **`http://localhost:8169`** (or `http://<host-ip>:8169` on your LAN).

> **Timezone note:** Scheduled news briefings and background notification alarms currently use **IST (`UTC+05:30`)** by default (see `IST_TZ` in `vaani/core/home_assistant.py`).

---

## WebUI Views & Features

### Global Top Bar & Service Lifecycle
- **Live Service Status Pill:** Displays `● RUNNING (uptime)`, `● RESTARTING…`, or `● STOPPED` via `/api/service/status`.
- **Service Controls:** One-click **↻ Restart** and **■ Stop Svc** buttons right in the header.
- **Config-Change Banner:** Whenever any setting is saved in the WebUI, background workers reload live and an unobtrusive banner notifies you of the changed section with one-click **Restart Service** or **Dismiss**.
- **Offline Auto-Reconnect Banner:** If the service is restarting or stopped, the page displays a clear status banner and automatically reconnects when the service comes back up.
- **Dockable / Detachable Audio Player:** Supports Bottom, Left, Right, and Detached draggable floating window modes, plus automatic playback pause/resume during announcements, reminders, and scheduled news.

### 1. YouTube & Playlists (`#youtube`)
- **Add URLs & Preview:** Paste single YouTube URLs or playlists, preview entries with instant cache detection, attach tags on add, and Play Now, Play Next, or Enqueue.
- **Playback Queue Control:** Play, true `SIGSTOP`/`SIGCONT` Pause/Resume, Skip, Stop, Move Up/Down, Repeat (`off` / `one` / `all`), Shuffle, Clear, and Delete (deleting the active track immediately interrupts playback).
- **Saved Playlists:** Create, edit, reorder, and launch SQLite-backed playlists.
- **Cache Browser & Cleanup:** Browse cached uploader folders, filter by tag, bulk-tag or enqueue cached MP3s, delete selected files (optionally pruning them from the queue), and prune old files.
- **Media Tags & Tagged Library:** Create, rename, color, and delete SQLite-backed tags shared across YouTube URLs, cached MP3s, playlists, and local files; filter across sources (`any` / `all`) and play all items matching a tag.
- **YouTube Settings:** Configure cache directory, `yt-dlp` audio quality, thumbnail/metadata embedding, keep-cache behavior, max cache files, and auto-play on enqueue.

### 2. Kids Science News (`#news`)
- **In-Process Scheduler Controls:** Start/Stop scheduled briefings (persisted in SQLite so the scheduler resumes on boot), Fetch Feeds Now, Dry-Run Preview (non-destructive), or Play Now.
- **Schedule & Quiet Hours:** Configure interval minutes, fixed clock minutes (`at_minutes`, e.g., `:15` & `:45`), active schedule blocks, and quiet hours window (IST).
- **Messages & Pools:** Manage announcement templates (`{interval}`), rotating intro/outro pools, time/next-update speech options, and chime counts/sounds.
- **RSS/Atom Feed Sources:** Add, remove, and live-test science feeds; inspect cached stories and playback cursor.
- **Custom Speak (TTS):** Send one-off announcements with optional chimes directly to the Echo.

### 3. Local Files & Settings (`#local`)
- **Local File Browser & Upload:** Browse whitelisted library folders (with tag filtering), upload MP3/WAV/M4A/FLAC/OGG files with optional tags, dry-run playback plans, and enqueue or play immediately.
- **Bluetooth & Home Assistant Settings:** Scan paired Bluetooth devices, set MAC address, auto-connect/disconnect behavior, A2DP sink volume, default sink restoration, HA URL/entities/volume, and write-only HA token updates (masked in all API responses).
- **Service, History & Logs Tab:** View systemd status, boot-enabled state, uptime, worker health, filterable playback history, and live `data/vaani.log` tail.

### 4. Alexa Control (`#alexa`)
- **Smart Home Switches & Presets:** One-click ON/OFF controls (pre-seeded with example switches) plus full CRUD for custom text-command presets.
- **Free-Form Commands & Weather:** Send arbitrary voice-equivalent text commands and weather announcements with default location support.
- **Quick Alarms, Timers & Reminders:** Send native Alexa alarm/timer/reminder commands.
- **Scheduled Notification Alarms & Reminders:** Background scheduler supporting spoken/announced notifications, chimes, volume override, follow-up Alexa commands, background audio playback, native Alexa Reminder sync, and JSON import/export (see [examples/alexa_alarms_example.json](examples/alexa_alarms_example.json)).

---

## Architecture & Module Map

```text
vaani/
├── vaani-ctl                        # Minimal systemd controller (install/start/stop/restart/status/logs)
├── config.example.json              # Sanitized configuration template (copy to config.json)
├── requirements.txt                 # Python dependencies
├── LICENSE                          # MIT License
├── systemd/
│   └── vaani.service.tmpl           # systemd --user unit template (Restart=always, WantedBy=default.target)
├── examples/
│   └── alexa_alarms_example.json    # Example scheduled notification alarms/reminders JSON
├── docs/
│   └── screenshots/                 # WebUI screenshots for README
├── vaani/
│   ├── __init__.py                  # Package constants (SERVICE_NAME, BRAND_NAME, DEFAULT_PORT=8169, __version__)
│   ├── app.py                       # FastAPI app factory & lifespan wiring all 3 background workers
│   ├── server.py                    # Systemd Uvicorn entrypoint (access_log=False, stdout + file logging)
│   ├── context.py                   # AppContext dependency container
│   ├── db.py                        # SQLite persistence & automatic schema migrations
│   ├── schemas.py                   # Pydantic v2 request/response models
│   ├── core/                        # Pure, CLI-free domain modules
│   │   ├── audio_backend.py         # Bluetooth/PipeWire/PulseAudio streaming + SIGSTOP/SIGCONT pause
│   │   ├── home_assistant.py        # HA REST client, scheduling helpers, news & audio orchestration
│   │   ├── rss_feeds.py             # RSS/Atom parser, TTS cleaner, boilerplate filter
│   │   └── youtube.py               # yt-dlp extraction, uploader-grouped MP3 cache, pruning
│   ├── services/                    # Stateful background workers & business logic
│   │   ├── service_manager.py       # systemd status inspection, config-change tracking, restart/stop
│   │   ├── config_service.py        # Atomic config.json reads/writes, token masking, save hooks
│   │   ├── news_scheduler.py        # In-process Kids Science News daemon thread
│   │   ├── queue_worker.py          # Single-consumer audio queue playback thread
│   │   ├── alarm_scheduler.py       # Background notification alarm/reminder thread
│   │   ├── youtube_service.py       # Queue, saved playlists, and cache operations
│   │   ├── local_service.py         # Folder browsing, uploads, and log tailing
│   │   └── alexa_service.py         # Presets, voice commands, weather, alarms/reminders
│   ├── routers/                     # FastAPI HTTP API endpoints
│   │   ├── service.py               # /api/status, /api/service/*, /api/history, /api/bluetooth, /api/logs
│   │   ├── youtube.py               # /api/youtube/*
│   │   ├── tags.py                  # /api/tags/*
│   │   ├── news.py                  # /api/news/*
│   │   ├── local.py                 # /api/local/*
│   │   └── alexa.py                 # /api/alexa/*
│   └── static/                      # Zero-build vanilla HTML/CSS/ES-modules SPA
│       ├── index.html
│       ├── css/styles.css
│       └── js/                      # app.js, api.js, tags.js, views/{youtube,news,local,alexa}.js
└── tests/
    ├── test_core_audio.py
    ├── test_core_feeds.py
    ├── test_core_ha.py
    ├── test_core_youtube.py
    └── test_vaani_api.py
```

### Runtime Data (auto-created, gitignored)
- `config.json`: Local Home Assistant, News, Chimes, Bluetooth & YouTube settings.
- `data/webui.db`: SQLite database (`queue_items`, `playlists`, `playlist_items`, `playback_history`, `local_library_dirs`, `alexa_presets`, `scheduled_alarms`, `ui_settings`, `tags`, `media_items`, `media_item_tags`).
- `data/echo-player-cache.json` & `data/echo-player-state.json`: Cached RSS stories, playback cursor, and rotation state.
- `data/vaani.log` & `data/uploads/`: Application log and uploaded local audio files.

---

## Key Design Decisions

1. **Unified Single-Process Daemon (ವಾಣಿ (Vaani) / `vaani.service`):** FastAPI's lifespan launches `QueueWorker`, `NewsScheduler`, and `AlarmScheduler` as coordinated daemon threads inside one `systemd` process.
2. **`systemd --user` + `loginctl enable-linger`:** Bluetooth (`bluetoothctl`) and PipeWire/PulseAudio (`pactl`/`pw-cat`/`paplay`) belong to the user's audio session. A user systemd unit with lingering starts automatically on boot before desktop login while retaining direct access to PipeWire and Bluetooth without root workarounds.
3. **WebUI-First Configuration + Live Reload:** `ConfigService` performs atomic writes to `config.json`, notifies `ServiceManager` on every save to live-reload schedulers, and surfaces a restart banner in the WebUI if a full service restart is desired.
4. **Split Persistence (`config.json` + SQLite):** Human-readable static configuration stays in `config.json`, while dynamic relational state lives in SQLite (`data/webui.db`).
5. **Clean Logs (`access_log=False`):** Uvicorn HTTP polling access logs are disabled so `journalctl --user -u vaani` and `data/vaani.log` stay focused on meaningful playback, schedule, and service events.
6. **Zero-Build Frontend:** Pure HTML, CSS, and native ES modules served directly by FastAPI — no Node/npm build pipeline to maintain.

---

## Running Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

---

## Roadmap

- Configurable timezone support (replacing the current IST default).
- Global Do Not Disturb (DND) toggle for silencing scheduled briefings and alarms.
- Audio sleep timer for YouTube & Local Audio playback.
- XML reminder import/export alongside JSON, plus one-click config/DB backup and log rotation.

---

## License

This project is licensed under the [MIT License](LICENSE).
