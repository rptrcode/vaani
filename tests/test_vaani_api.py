"""Unit and integration tests for the vaani FastAPI service, workers, and systemd ctl."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from fastapi.testclient import TestClient

    FASTAPI_AVAILABLE = True
except ImportError:
    FASTAPI_AVAILABLE = False

from vaani.core import home_assistant as ha_mod  # noqa: E402
from vaani.core import rss_feeds as news_mod  # noqa: E402
from vaani.core import youtube as yt_mod  # noqa: E402


def _sample_config(cache_dir: Path) -> dict:
    return {
        "home_assistant": {
            "url": "http://localhost:8123",
            "token": "secret_long_lived_token_1234567890",
            "token_env": "HA_TOKEN_TEST_UNUSED",
            "device_id": "dev_echo_123",
            "announce_entity": "notify.echo_announce",
            "speak_entity": "notify.echo_speak",
            "media_player_entity": "media_player.echo",
            "volume_level": 0.5,
        },
        "chimes": {
            "enabled": True,
            "sound": "amzn_sfx_doorbell_chime_01",
            "chime_duration_seconds": 3.5,
            "min_call_gap_seconds": 1.5,
            "before_intro": 1,
            "before_outro": 1,
            "after_outro": 2,
            "speech_words_per_second": 2.2,
            "speech_buffer_seconds": 3,
        },
        "schedule": {
            "interval_minutes": 30,
            "at_minutes": [15, 45],
            "align_to_minute": 0,
            "quiet_hours": {
                "enabled": False,
                "after": "08:00:00",
                "before": "21:00:00",
            },
        },
        "announcements": {
            "announce_time": True,
            "announce_next_update": True,
            "selection_mode": "rotate",
            "pool": [
                "Hey Kid! Time for {interval} science news!",
                "Lab coats on for science news!",
            ],
        },
        "news": {
            "stories_per_play": 2,
            "shuffle_stories": False,
            "pause_between_stories_seconds": 2,
            "max_chars": 1500,
            "cache_refresh_hours": 12,
            "max_cached_stories": 50,
            "timeout_seconds": 10,
            "intro_text": "Here is your science news.",
            "outro_text": "Stay curious!",
            "feeds": ["https://example.com/science.xml"],
        },
        "audio": {
            "backend": "bluetooth",
            "bluetooth": {
                "mac_address": "00:11:22:33:44:55",
                "device_name": "Echo Dot-Test",
                "auto_connect": True,
                "disconnect_after": True,
                "connect_timeout_seconds": 15,
                "connect_retries": 2,
                "sink_wait_seconds": 10,
                "post_connect_delay_seconds": 2.5,
                "restore_default_sink": True,
                "sink_volume_percent": None,
                "alexa_connect_command": "connect bluetooth",
            },
            "youtube": {
                "cache_dir": str(cache_dir),
                "audio_quality": "0",
                "embed_thumbnail": True,
                "embed_metadata": True,
                "keep_cache": True,
                "max_cache_files": None,
                "download_timeout_seconds": 300,
            },
        },
    }


@unittest.skipUnless(FASTAPI_AVAILABLE, "FastAPI not installed in current Python interpreter")
class TestVaaniAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "data"
        self.cache_dir = self.root / "yt-cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.root / "config.json"
        self.db_path = self.data_dir / "webui.db"
        self.config_path.write_text(
            json.dumps(_sample_config(self.cache_dir), indent=2),
            encoding="utf-8",
        )

        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "echo-player-cache.json").write_text(
            json.dumps(
                {
                    "fetched_at": datetime.now(timezone.utc).isoformat(),
                    "count": 3,
                    "shuffled": False,
                    "errors": [],
                    "stories": [
                        {
                            "title": "Mars Rover Finds Crystals",
                            "summary": "Scientists found bright mineral crystals on Mars.",
                            "link": "https://example.com/1",
                            "source": "Science Daily",
                        },
                        {
                            "title": "Deep Sea Glowing Octopus",
                            "summary": "Explorers filmed a tiny glowing octopus in the Pacific.",
                            "link": "https://example.com/2",
                            "source": "Science Daily",
                        },
                        {
                            "title": "Solar Sail Reaches Orbit",
                            "summary": "A spacecraft powered only by sunlight unfurled its sail.",
                            "link": "https://example.com/3",
                            "source": "Smithsonian",
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )

        uploader_a = self.cache_dir / "Anand Audio"
        uploader_b = self.cache_dir / "TN Krishnan"
        uploader_a.mkdir(parents=True, exist_ok=True)
        uploader_b.mkdir(parents=True, exist_ok=True)
        self.mp3_a = uploader_a / "Karabuu [niW4eQ6aASI].mp3"
        self.mp3_b = uploader_b / "Raghuvamsa [5fkGxjPul5I].mp3"
        self.mp3_a.write_bytes(b"ID3-fake-mp3-a" * 100)
        self.mp3_b.write_bytes(b"ID3-fake-mp3-b" * 100)

        self.played_calls: list[dict] = []

        def fake_play_audio_file(**kwargs):
            self.played_calls.append(kwargs)
            return {
                "is_url": False,
                "source": kwargs["audio_file"],
                "device_name": "Echo Dot-Test",
                "duration_seconds": 120.0,
                "disconnected_after": bool(kwargs.get("disconnect_after", True)),
                "stopped_early": False,
            }

        from vaani.app import create_app

        self.app = create_app(
            config_path=self.config_path,
            data_dir=self.data_dir,
            db_path=self.db_path,
            play_fn=fake_play_audio_file,
            start_workers=False,
        )
        self.client = TestClient(self.app)
        self.client.__enter__()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        self.tmp.cleanup()

    def test_index_static_assets_and_global_status(self) -> None:
        for asset in (
            "/",
            "/static/css/styles.css",
            "/static/js/app.js",
            "/static/js/api.js",
            "/static/js/tags.js",
            "/static/js/views/youtube.js",
            "/static/js/views/news.js",
            "/static/js/views/local.js",
            "/static/js/views/alexa.js",
            "/openapi.json",
        ):
            r = self.client.get(asset)
            self.assertEqual(r.status_code, 200, f"Asset failed: {asset}")

        res = self.client.get("/")
        self.assertIn("ವಾಣಿ", res.text)
        self.assertIn("(Vaani)", res.text)
        self.assertEqual(res.headers.get("cache-control"), "no-cache")
        css_res = self.client.get("/static/css/styles.css")
        self.assertEqual(css_res.headers.get("cache-control"), "no-cache")

        openapi = self.client.get("/openapi.json").json()
        self.assertEqual(openapi["info"]["title"], "ವಾಣಿ (Vaani)")

        st = self.client.get("/api/status")
        self.assertEqual(st.status_code, 200)
        body = st.json()
        self.assertEqual(body["audio_target"]["device_name"], "Echo Dot-Test")
        self.assertEqual(body["news"]["cached_total"], 3)
        self.assertEqual(body["service"]["name"], "vaani")
        self.assertEqual(body["service"]["display_name"], "ವಾಣಿ (Vaani)")
        self.assertEqual(body["service"]["state"], "running")
        self.assertFalse(body["service"]["pending_restart"])
        # Token must be masked and never returned in raw form
        self.assertEqual(body["config"]["home_assistant"]["token"], "")
        self.assertTrue(body["config"]["home_assistant"]["token_configured"])

    def test_service_config_change_tracking_and_reload(self) -> None:
        svc0 = self.client.get("/api/service/status").json()
        self.assertEqual(svc0["service"]["config_revision"], 0)
        self.assertFalse(svc0["service"]["pending_restart"])

        # Saving settings triggers config_revision increment + pending_restart banner flag
        upd = self.client.put(
            "/api/youtube/settings",
            json={"audio_quality": "2", "keep_cache": True},
        )
        self.assertEqual(upd.status_code, 200)

        svc1 = self.client.get("/api/service/status").json()
        self.assertEqual(svc1["service"]["config_revision"], 1)
        self.assertEqual(svc1["service"]["last_config_section"], "youtube")
        self.assertTrue(svc1["service"]["pending_restart"])

        # Reload clears pending_restart cleanly
        rel = self.client.post("/api/service/reload")
        self.assertEqual(rel.status_code, 200)
        self.assertTrue(rel.json()["ok"])
        self.assertFalse(rel.json()["service"]["pending_restart"])

    def test_news_scheduler_start_stop_persists_enabled_setting(self) -> None:
        st_stop = self.client.post("/api/news/stop")
        self.assertEqual(st_stop.status_code, 200)
        self.assertFalse(st_stop.json()["status"]["daemon_running"])
        self.assertFalse(
            self.app.state.ctx.db.get_ui_settings()["news_scheduler_enabled"]
        )

        st_start = self.client.post("/api/news/start", json={"play_immediately": False})
        self.assertEqual(st_start.status_code, 200)
        self.assertTrue(st_start.json()["status"]["daemon_running"])
        self.assertTrue(st_start.json()["status"]["thread_alive"])
        self.assertTrue(
            self.app.state.ctx.db.get_ui_settings()["news_scheduler_enabled"]
        )

        # Cleanly stop background news thread created by /api/news/start
        self.app.state.ctx.news_scheduler.shutdown()

    def test_youtube_resolve_add_queue_reorder_and_delete(self) -> None:
        fake_entries = [
            yt_mod.MediaEntry(
                url="https://www.youtube.com/watch?v=abc12345678",
                video_id="abc12345678",
                title="Track One",
                uploader="Artist A",
                duration_seconds=210.0,
                cached_path=None,
            ),
            yt_mod.MediaEntry(
                url="https://www.youtube.com/watch?v=def98765432",
                video_id="def98765432",
                title="Track Two",
                uploader="Artist B",
                duration_seconds=185.0,
                cached_path=None,
            ),
        ]

        with mock.patch.object(
            yt_mod, "resolve_url_entries", return_value=fake_entries
        ):
            r_prev = self.client.post(
                "/api/youtube/resolve",
                json={
                    "url": "https://www.youtube.com/playlist?list=PL123",
                    "allow_playlist": True,
                },
            )
            self.assertEqual(r_prev.status_code, 200)
            self.assertEqual(r_prev.json()["count"], 2)

            r_add = self.client.post(
                "/api/youtube/add",
                json={
                    "url": "https://www.youtube.com/playlist?list=PL123",
                    "allow_playlist": True,
                    "mode": "enqueue",
                },
            )
            self.assertEqual(r_add.status_code, 200)
            self.assertEqual(r_add.json()["count"], 2)

        q = self.client.get("/api/youtube/queue").json()["items"]
        self.assertEqual([i["title"] for i in q], ["Track One", "Track Two"])

        moved = self.client.post(
            f"/api/youtube/queue/{q[1]['id']}/move",
            json={"direction": "up"},
        ).json()["items"]
        self.assertEqual([i["title"] for i in moved], ["Track Two", "Track One"])

        ctrl = self.client.patch(
            "/api/youtube/queue/controls",
            json={"repeat_mode": "all", "shuffle": True},
        )
        self.assertEqual(ctrl.status_code, 200)
        self.assertEqual(ctrl.json()["ui_settings"]["repeat_mode"], "all")
        self.assertTrue(ctrl.json()["ui_settings"]["shuffle"])

        del_res = self.client.delete(f"/api/youtube/queue/{moved[0]['id']}")
        self.assertEqual(del_res.status_code, 200)
        q_after = self.client.get("/api/youtube/queue").json()["items"]
        self.assertEqual(len(q_after), 1)

    def test_saved_playlists_crud_and_play(self) -> None:
        created = self.client.post(
            "/api/youtube/playlists",
            json={"name": "Morning Classics", "description": "Carnatic favorites"},
        )
        self.assertEqual(created.status_code, 200)
        pid = created.json()["playlist"]["id"]

        dup = self.client.post(
            "/api/youtube/playlists", json={"name": "Morning Classics"}
        )
        self.assertEqual(dup.status_code, 409)

        add1 = self.client.post(
            f"/api/youtube/playlists/{pid}/items",
            json={
                "source_type": "cached",
                "source": str(self.mp3_a),
                "title": "Karabuu",
                "uploader": "Anand Audio",
                "video_id": "niW4eQ6aASI",
            },
        )
        self.assertEqual(add1.status_code, 200)
        self.assertEqual(add1.json()["playlist"]["item_count"], 1)

        play_res = self.client.post(
            f"/api/youtube/playlists/{pid}/play",
            json={"replace_queue": True, "shuffle": False, "start_playback": False},
        )
        self.assertEqual(play_res.status_code, 200)
        self.assertEqual(play_res.json()["enqueued_count"], 1)

        del_pl = self.client.delete(f"/api/youtube/playlists/{pid}")
        self.assertEqual(del_pl.status_code, 200)

    def test_youtube_cache_list_delete_and_path_traversal_guard(self) -> None:
        listing = self.client.get("/api/youtube/cache").json()
        self.assertEqual(listing["total_tracks"], 2)

        self.client.post(
            "/api/youtube/queue",
            json={
                "mode": "enqueue",
                "items": [
                    {
                        "source_type": "cached",
                        "source": str(self.mp3_a),
                        "local_path": str(self.mp3_a),
                        "title": "Karabuu",
                        "video_id": "niW4eQ6aASI",
                    }
                ],
            },
        )

        bad_del = self.client.post(
            "/api/youtube/cache/delete",
            json={"paths": [str(self.config_path)]},
        ).json()
        self.assertEqual(bad_del["deleted_count"], 0)
        self.assertTrue(self.config_path.exists())

        ok_del = self.client.post(
            "/api/youtube/cache/delete",
            json={"paths": [str(self.mp3_a)], "remove_from_queue": True},
        ).json()
        self.assertEqual(ok_del["deleted_count"], 1)
        self.assertFalse(self.mp3_a.exists())
        self.assertFalse(self.mp3_a.parent.exists())
        self.assertEqual(len(ok_del["removed_queue_ids"]), 1)
        self.assertEqual(len(self.client.get("/api/youtube/queue").json()["items"]), 0)

    def test_youtube_settings_persist_to_config_and_sqlite(self) -> None:
        res = self.client.put(
            "/api/youtube/settings",
            json={
                "audio_quality": "2",
                "keep_cache": False,
                "max_cache_files": 25,
                "repeat_mode": "one",
                "auto_play_on_enqueue": True,
            },
        )
        self.assertEqual(res.status_code, 200)
        raw_cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(raw_cfg["audio"]["youtube"]["audio_quality"], "2")
        self.assertFalse(raw_cfg["audio"]["youtube"]["keep_cache"])
        self.assertEqual(raw_cfg["audio"]["youtube"]["max_cache_files"], 25)
        self.assertEqual(res.json()["ui_settings"]["repeat_mode"], "one")
        self.assertTrue(res.json()["ui_settings"]["auto_play_on_enqueue"])

    def test_queue_worker_plays_pauses_resumes_and_interrupts_on_delete(self) -> None:
        started_event = threading.Event()
        paused_observed = threading.Event()
        resumed_observed = threading.Event()
        stopped_observed = threading.Event()

        def blocking_play(**kwargs):
            started_event.set()
            stop_fn = kwargs["stop_event_fn"]
            pause_fn = kwargs["pause_event_fn"]
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                if pause_fn():
                    paused_observed.set()
                elif paused_observed.is_set():
                    resumed_observed.set()
                if stop_fn():
                    stopped_observed.set()
                    return {"stopped_early": True, "device_name": "Echo Dot-Test"}
                time.sleep(0.02)
            return {"stopped_early": False, "device_name": "Echo Dot-Test"}

        from vaani.app import create_app

        worker_app = create_app(
            config_path=self.config_path,
            data_dir=self.data_dir,
            db_path=self.root / "worker_test.db",
            play_fn=blocking_play,
            start_workers=True,
        )
        with TestClient(worker_app) as client:
            add = client.post(
                "/api/youtube/queue",
                json={
                    "mode": "play_now",
                    "items": [
                        {
                            "source_type": "cached",
                            "source": str(self.mp3_b),
                            "local_path": str(self.mp3_b),
                            "title": "Raghuvamsa",
                        }
                    ],
                },
            )
            self.assertEqual(add.status_code, 200)
            item_id = add.json()["added"][0]["id"]
            self.assertTrue(started_event.wait(timeout=2.0))

            p_res = client.post("/api/youtube/queue/pause")
            self.assertEqual(p_res.status_code, 200)
            self.assertTrue(p_res.json()["playback"]["is_paused"])
            self.assertTrue(paused_observed.wait(timeout=2.0))

            r_res = client.post("/api/youtube/queue/pause")
            self.assertEqual(r_res.status_code, 200)
            self.assertFalse(r_res.json()["playback"]["is_paused"])
            self.assertTrue(resumed_observed.wait(timeout=2.0))

            del_r = client.delete(f"/api/youtube/queue/{item_id}")
            self.assertEqual(del_r.status_code, 200)
            self.assertTrue(stopped_observed.wait(timeout=2.0))

    def test_news_config_dry_run_and_feed_tester(self) -> None:
        upd = self.client.put(
            "/api/news/config",
            json={
                "schedule": {
                    "interval_minutes": 45,
                    "at_minutes": [10, 40],
                    "quiet_hours": {
                        "enabled": True,
                        "after": "07:30:00",
                        "before": "20:30:00",
                    },
                },
                "announcements": {
                    "selection_mode": "random",
                    "announce_time": False,
                    "pool": ["Science blast every {interval}!"],
                },
                "news": {
                    "stories_per_play": 2,
                    "feeds": [
                        "https://www.snexplores.org/feed",
                        "https://www.sciencedaily.com/rss/top/science.xml",
                    ],
                },
                "chimes": {
                    "enabled": True,
                    "before_intro": 2,
                },
            },
        )
        self.assertEqual(upd.status_code, 200)
        cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(cfg["schedule"]["at_minutes"], [10, 40])
        self.assertTrue(cfg["schedule"]["quiet_hours"]["enabled"])
        self.assertEqual(cfg["announcements"]["selection_mode"], "random")
        self.assertEqual(len(cfg["news"]["feeds"]), 2)
        self.assertEqual(cfg["chimes"]["before_intro"], 2)

        before_cursor = self.client.get("/api/news/status").json()["story_cursor"]
        preview = self.client.post("/api/news/play-now", json={"dry_run": True})
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(len(preview.json()["batch"]["titles"]), 2)
        after_cursor = self.client.get("/api/news/status").json()["story_cursor"]
        self.assertEqual(before_cursor, after_cursor)

        speak = self.client.post(
            "/api/news/speak",
            json={"text": "Hello <b>Alex</b> & friends!", "dry_run": True, "chimes_before": 1},
        )
        self.assertEqual(speak.status_code, 200)
        self.assertEqual(speak.json()["result"]["text"], "Hello Alex and friends!")

        with mock.patch.object(
            news_mod,
            "fetch_feed",
            return_value=[
                news_mod.NewsItem(
                    title="Volcano on Io",
                    summary="Huge lava lake spotted on Jupiter's moon.",
                    link="https://example.com/io",
                    source="Test Science Feed",
                )
            ],
        ):
            t_res = self.client.post(
                "/api/news/test-feed",
                json={"url": "https://example.com/feed.xml"},
            )
            self.assertEqual(t_res.status_code, 200)
            self.assertEqual(t_res.json()["story_count"], 1)

    def test_local_browse_upload_dry_run_and_global_settings(self) -> None:
        up = self.client.post(
            "/api/local/upload",
            files={"file": ("bedtime_story.mp3", b"ID3-audio-bytes", "audio/mpeg")},
        )
        self.assertEqual(up.status_code, 200)
        uploaded_path = up.json()["file"]["path"]
        self.assertTrue(Path(uploaded_path).exists())

        bad_up = self.client.post(
            "/api/local/upload",
            files={"file": ("script.sh", b"#!/bin/sh", "text/plain")},
        )
        self.assertEqual(bad_up.status_code, 400)

        b = self.client.get(
            "/api/local/browse", params={"path": str(self.data_dir / "uploads")}
        )
        self.assertEqual(b.status_code, 200)
        self.assertEqual(b.json()["file_count"], 1)

        plan = self.client.post(
            "/api/local/play",
            json={"file_path": uploaded_path, "mode": "dry_run", "sink_volume_percent": 80},
        )
        self.assertEqual(plan.status_code, 200)
        self.assertEqual(plan.json()["plan"]["sink_volume_percent"], 80)

        s_res = self.client.put(
            "/api/local/settings",
            json={
                "bluetooth": {
                    "mac_address": "aa-bb-cc-dd-ee-ff",
                    "device_name": "Bedroom Echo",
                    "sink_volume_percent": 90,
                },
                "home_assistant": {
                    "url": "http://192.168.1.50:8123",
                    "token": "",
                    "volume_level": 0.65,
                },
            },
        )
        self.assertEqual(s_res.status_code, 200)
        cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(cfg["audio"]["bluetooth"]["mac_address"], "AA:BB:CC:DD:EE:FF")
        self.assertEqual(cfg["home_assistant"]["url"], "http://192.168.1.50:8123")
        self.assertEqual(
            cfg["home_assistant"]["token"], "secret_long_lived_token_1234567890"
        )

        del_bad = self.client.delete(
            "/api/local/upload", params={"file_path": str(self.mp3_b)}
        )
        self.assertEqual(del_bad.status_code, 400)
        del_ok = self.client.delete(
            "/api/local/upload", params={"file_path": uploaded_path}
        )
        self.assertEqual(del_ok.status_code, 200)
        self.assertFalse(Path(uploaded_path).exists())

    def test_alexa_control_commands_switches_weather_alarms_and_settings(self) -> None:
        ov = self.client.get("/api/alexa/overview")
        self.assertEqual(ov.status_code, 200)
        presets = ov.json()["presets"]
        light1 = next((p for p in presets if p["name"] == "Living Room Light"), None)
        lamp2 = next((p for p in presets if p["name"] == "Bedroom Lamp"), None)
        self.assertIsNotNone(light1)
        self.assertIsNotNone(lamp2)
        self.assertEqual(light1["command_text"], "turn on living room light")
        self.assertEqual(light1["off_command_text"], "turn off living room light")

        sent_commands: list[tuple[str, str]] = []
        sent_volumes: list[tuple[str, float]] = []
        sent_sounds: list[tuple[str, str]] = []

        with (
            mock.patch.object(
                ha_mod.HomeAssistantClient,
                "send_text_command",
                side_effect=lambda dev, cmd: sent_commands.append((dev, cmd)),
            ),
            mock.patch.object(
                ha_mod.HomeAssistantClient,
                "set_volume",
                side_effect=lambda ent, vol: sent_volumes.append((ent, vol)),
            ),
            mock.patch.object(
                ha_mod.HomeAssistantClient,
                "send_sound",
                side_effect=lambda dev, snd: sent_sounds.append((dev, snd)),
            ),
        ):
            r_on = self.client.post(
                f"/api/alexa/presets/{light1['id']}/trigger",
                json={"action": "on"},
            )
            self.assertEqual(r_on.status_code, 200)
            r_off = self.client.post(
                f"/api/alexa/presets/{lamp2['id']}/trigger",
                json={"action": "off"},
            )
            self.assertEqual(r_off.status_code, 200)

            r_cmd = self.client.post(
                "/api/alexa/command",
                json={"command": "announce dinner is ready"},
            )
            self.assertEqual(r_cmd.status_code, 200)

            r_w = self.client.post(
                "/api/alexa/weather",
                json={"mode": "today", "location": "Seattle"},
            )
            self.assertEqual(r_w.status_code, 200)
            self.assertEqual(
                r_w.json()["command"], "what is the weather today in Seattle"
            )

            r_alarm = self.client.post(
                "/api/alexa/alarm",
                json={
                    "kind": "alarm",
                    "time": "07:30",
                    "recurrence": "weekdays",
                    "label": "school",
                },
            )
            self.assertEqual(r_alarm.status_code, 200)
            self.assertEqual(
                r_alarm.json()["command"],
                "set an alarm for weekdays at 7:30 AM named school",
            )

            r_timer = self.client.post(
                "/api/alexa/alarm",
                json={"kind": "timer", "duration_minutes": 15, "label": "homework"},
            )
            self.assertEqual(r_timer.status_code, 200)
            self.assertEqual(
                r_timer.json()["command"], "set a homework timer for 15 minutes"
            )

            r_rem = self.client.post(
                "/api/alexa/alarm",
                json={"kind": "reminder", "time": "18:00", "label": "water plants"},
            )
            self.assertEqual(r_rem.status_code, 200)
            self.assertEqual(
                r_rem.json()["command"], "remind me at 6 PM to water plants"
            )

            r_vol = self.client.post("/api/alexa/volume", json={"volume_level": 0.6})
            self.assertEqual(r_vol.status_code, 200)
            r_snd = self.client.post("/api/alexa/sound", json={"count": 1})
            self.assertEqual(r_snd.status_code, 200)

        self.assertEqual(sent_commands[0], ("dev_echo_123", "turn on living room light"))
        self.assertEqual(sent_commands[1], ("dev_echo_123", "turn off bedroom lamp"))
        self.assertEqual(sent_volumes, [("media_player.echo", 0.6)])
        self.assertEqual(len(sent_sounds), 1)

        hist = self.client.get("/api/history", params={"category": "alexa"}).json()
        self.assertGreaterEqual(hist["count"], 7)

        created = self.client.post(
            "/api/alexa/presets",
            json={
                "name": "Bedroom Fan",
                "category": "switch",
                "command_text": "turn on bedroom fan",
                "off_command_text": "turn off bedroom fan",
                "icon": "🌀",
            },
        )
        self.assertEqual(created.status_code, 200)
        pid = created.json()["preset"]["id"]

        updated = self.client.patch(
            f"/api/alexa/presets/{pid}",
            json={"name": "Master Fan"},
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["preset"]["name"], "Master Fan")

        deleted = self.client.delete(f"/api/alexa/presets/{pid}")
        self.assertEqual(deleted.status_code, 200)

        cfg_upd = self.client.put(
            "/api/alexa/settings",
            json={
                "alexa_default_weather_location": "Mysuru",
                "alexa_confirm_destructive": False,
                "chime_sound": "amzn_sfx_bell_short_chime_01",
            },
        )
        self.assertEqual(cfg_upd.status_code, 200)
        self.assertEqual(
            cfg_upd.json()["overview"]["settings"]["alexa_default_weather_location"],
            "Mysuru",
        )
        raw_cfg = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(raw_cfg["chimes"]["sound"], "amzn_sfx_bell_short_chime_01")

    def test_sqlite_v1_to_v3_migration_preserves_history_and_allows_alexa(self) -> None:
        from vaani.db import Database

        v1_db = self.root / "legacy_v1.db"
        conn = sqlite3.connect(str(v1_db))
        conn.executescript(
            """
            CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            INSERT INTO schema_meta(key, value) VALUES('version', '1');
            CREATE TABLE playback_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL CHECK(category IN ('youtube', 'cached', 'local', 'news', 'tts')),
                title TEXT NOT NULL,
                source TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'completed',
                details TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            INSERT INTO playback_history(category, title, source, status, details, created_at)
            VALUES('news', 'Old News', '', 'completed', '', '2026-12-06T00:00:00+00:00');
            """
        )
        conn.commit()
        conn.close()

        db = Database(v1_db)
        old_rows = db.list_history()
        self.assertEqual(len(old_rows), 1)
        self.assertEqual(old_rows[0]["title"], "Old News")
        db.add_history("alexa", "Living Room Light (ON)", source="turn on living room light")
        self.assertEqual(len(db.list_history(category="alexa")), 1)
        self.assertTrue(any(p["name"] == "Living Room Light" for p in db.list_alexa_presets()))

    def test_scheduled_notification_alarms_examples_sync_and_background_tick(self) -> None:
        example_path = REPO_ROOT / "examples" / "alexa_alarms_example.json"
        example_payload = json.loads(example_path.read_text(encoding="utf-8"))
        imp = self.client.post(
            "/api/alexa/alarms/import",
            json={"alarms": example_payload["alarms"], "replace_existing": True},
        )
        self.assertEqual(imp.status_code, 200)
        self.assertEqual(imp.json()["imported_count"], len(example_payload["alarms"]))

        listed = self.client.get("/api/alexa/alarms").json()
        self.assertEqual(len(listed["alarms"]), len(example_payload["alarms"]))
        self.assertTrue(len(listed["examples"]) >= 3)
        exported = self.client.get("/api/alexa/alarms/export").json()
        self.assertEqual(len(exported["alarms"]), len(example_payload["alarms"]))

        morning = next(a for a in listed["alarms"] if a["time_hm"] == "07:00")

        dry = self.client.post(
            f"/api/alexa/alarms/{morning['id']}/trigger",
            json={"dry_run": True, "background": False},
        )
        self.assertEqual(dry.status_code, 200)
        plan = dry.json()["plan"]
        self.assertIn("7 AM", plan["rendered_message"])
        self.assertIn("remind me every weekday at 7 AM to", plan["alexa_reminder_command"])

        sent_cmds: list[tuple[str, str]] = []
        sent_notifies: list[tuple[str, str]] = []
        sent_sounds: list[tuple[str, str]] = []
        sent_vols: list[tuple[str, float]] = []

        with (
            mock.patch.object(
                ha_mod.HomeAssistantClient,
                "send_text_command",
                side_effect=lambda dev, cmd: sent_cmds.append((dev, cmd)),
            ),
            mock.patch.object(
                ha_mod.HomeAssistantClient,
                "send_notify",
                side_effect=lambda ent, msg: sent_notifies.append((ent, msg)),
            ),
            mock.patch.object(
                ha_mod.HomeAssistantClient,
                "send_sound",
                side_effect=lambda dev, snd: sent_sounds.append((dev, snd)),
            ),
            mock.patch.object(
                ha_mod.HomeAssistantClient,
                "set_volume",
                side_effect=lambda ent, vol: sent_vols.append((ent, vol)),
            ),
            mock.patch.object(ha_mod.time, "sleep", return_value=None),
        ):
            sync = self.client.post(
                f"/api/alexa/alarms/{morning['id']}/sync-reminder",
                json={"dry_run": False},
            )
            self.assertEqual(sync.status_code, 200)
            self.assertEqual(len(sent_cmds), 1)
            self.assertIn("remind me every weekday at 7 AM", sent_cmds[0][1])

            sent_cmds.clear()
            ctx = self.app.state.ctx
            mon_7am = datetime(2026, 12, 7, 7, 0, 10, tzinfo=ha_mod.IST_TZ)
            fired_1 = ctx.alarm_scheduler.tick_once(now=mon_7am, background=False)
            self.assertEqual(fired_1, [morning["id"]])
            fired_2 = ctx.alarm_scheduler.tick_once(now=mon_7am, background=False)
            self.assertEqual(fired_2, [])

            self.assertEqual(sent_vols, [("media_player.echo", 0.6)])
            self.assertEqual(len(sent_sounds), 2)
            self.assertEqual(len(sent_notifies), 1)
            self.assertEqual(sent_notifies[0][0], "notify.echo_speak")
            self.assertIn("7 AM", sent_notifies[0][1])
            self.assertEqual(sent_cmds, [("dev_echo_123", "turn on living room light")])

            once_res = self.client.post(
                "/api/alexa/alarms",
                json={
                    "name": "One-Time Music Bell",
                    "time_hm": "08:15",
                    "recurrence": "once",
                    "notification_message": "Time for {name}!",
                    "notify_mode": "announce",
                    "chimes_before": 0,
                    "audio_source": str(self.mp3_a),
                },
            )
            self.assertEqual(once_res.status_code, 200)
            once_id = once_res.json()["alarm"]["id"]

            mon_815 = datetime(2026, 12, 7, 8, 15, 0, tzinfo=ha_mod.IST_TZ)
            fired_once = ctx.alarm_scheduler.tick_once(now=mon_815, background=False)
            self.assertEqual(fired_once, [once_id])
            refreshed = ctx.db.get_scheduled_alarm(once_id)
            self.assertEqual(refreshed["enabled"], 0)
            q_items = self.client.get("/api/youtube/queue").json()["items"]
            self.assertTrue(any(it["local_path"] == str(self.mp3_a) for it in q_items))

        p_res = self.client.post("/api/alexa/alarms/scheduler", json={"enabled": False})
        self.assertEqual(p_res.status_code, 200)
        self.assertFalse(p_res.json()["scheduler"]["enabled"])

    def test_playback_auto_pauses_for_announcements_news_and_reminders(self) -> None:
        started_event = threading.Event()
        release_track = threading.Event()
        observed_pause_states: list[bool] = []

        def blocking_play(**kwargs):
            started_event.set()
            stop_fn = kwargs["stop_event_fn"]
            pause_fn = kwargs["pause_event_fn"]
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline and not release_track.is_set():
                if stop_fn():
                    return {"stopped_early": True, "device_name": "Echo Dot-Test"}
                release_track.wait(0.01)
            return {"stopped_early": False, "device_name": "Echo Dot-Test"}

        from vaani.app import create_app

        worker_app = create_app(
            config_path=self.config_path,
            data_dir=self.data_dir,
            db_path=self.root / "autopause_test.db",
            play_fn=blocking_play,
            start_workers=True,
        )

        with TestClient(worker_app) as client:
            ctx = worker_app.state.ctx
            # Start a local audio track
            add = client.post(
                "/api/local/play",
                json={"file_path": str(self.mp3_b), "mode": "play_now"},
            )
            self.assertEqual(add.status_code, 200)
            self.assertTrue(started_event.wait(timeout=2.0))
            self.assertFalse(ctx.queue_worker.get_state()["is_paused"])

            def record_pause_on_notify(ent, msg, **kwargs):
                st = ctx.queue_worker.get_state()
                observed_pause_states.append(st["is_paused"] and st["paused_for_announcement"])
                return {}

            with (
                mock.patch.object(
                    ha_mod.HomeAssistantClient,
                    "send_notify",
                    side_effect=record_pause_on_notify,
                ),
                mock.patch.object(
                    ha_mod.HomeAssistantClient, "set_volume", return_value={}
                ),
                mock.patch.object(
                    ha_mod.HomeAssistantClient, "send_sound", return_value={}
                ),
                mock.patch.object(ha_mod.time, "sleep", return_value=None),
                mock.patch("vaani.services.queue_worker.time.sleep", return_value=None),
            ):
                # 1. Custom TTS announcement pauses active playback then resumes
                sp = client.post(
                    "/api/news/speak",
                    json={"text": "Dinner is ready!", "dry_run": False},
                )
                self.assertEqual(sp.status_code, 200)
                self.assertEqual(observed_pause_states, [True])
                self.assertFalse(ctx.queue_worker.get_state()["is_paused"])

                # 2. Scheduled/manual Science News pauses active playback then resumes
                observed_pause_states.clear()
                nw = client.post("/api/news/play-now", json={"dry_run": False})
                self.assertEqual(nw.status_code, 200)
                self.assertTrue(observed_pause_states and all(observed_pause_states))
                self.assertFalse(ctx.queue_worker.get_state()["is_paused"])

                # 3. Scheduled alarm/reminder pauses active playback then resumes
                observed_pause_states.clear()
                al = client.post(
                    "/api/alexa/alarms",
                    json={
                        "name": "Homework Bell",
                        "time_hm": "18:30",
                        "recurrence": "daily",
                        "notification_message": "Time for homework!",
                        "notify_mode": "speak",
                        "chimes_before": 0,
                    },
                )
                self.assertEqual(al.status_code, 200)
                mon_1830 = datetime(2026, 12, 7, 18, 30, 0, tzinfo=ha_mod.IST_TZ)
                ctx.alarm_scheduler.tick_once(now=mon_1830, background=False)
                self.assertEqual(observed_pause_states, [True])
                self.assertFalse(ctx.queue_worker.get_state()["is_paused"])

                # 4. If user manually paused first, announcement must NOT resume playback
                client.post("/api/youtube/queue/pause")
                self.assertTrue(ctx.queue_worker.get_state()["is_paused"])
                self.assertTrue(ctx.queue_worker.get_state()["user_paused"])
                client.post(
                    "/api/news/speak",
                    json={"text": "Quick note", "dry_run": False},
                )
                self.assertTrue(ctx.queue_worker.get_state()["is_paused"])
                self.assertTrue(ctx.queue_worker.get_state()["user_paused"])

            release_track.set()
            client.post("/api/youtube/queue/stop")

    def test_tags_crud_youtube_cached_playlists_local_and_play_by_tag(self) -> None:
        # 1. Tag CRUD & case-insensitive uniqueness
        c1 = self.client.post("/api/tags", json={"name": "Carnatic"})
        self.assertEqual(c1.status_code, 200)
        tag_carnatic = c1.json()["tag"]

        dup = self.client.post("/api/tags", json={"name": "carnatic"})
        self.assertEqual(dup.status_code, 409)

        c2 = self.client.post("/api/tags", json={"name": "Sleep"})
        self.assertEqual(c2.status_code, 200)
        tag_sleep = c2.json()["tag"]

        renamed = self.client.patch(
            f"/api/tags/{tag_sleep['id']}", json={"name": "Bedtime"}
        )
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()["tag"]["name"], "Bedtime")

        # 2. Add YouTube URL with tags -> shared across Queue, Cached MP3 & Playlists via yt:<video_id>
        fake_entry = yt_mod.MediaEntry(
            url="https://www.youtube.com/watch?v=5fkGxjPul5I",
            video_id="5fkGxjPul5I",
            title="Raghuvamsa",
            uploader="TN Krishnan",
            duration_seconds=240.0,
            cached_path=self.mp3_b,
        )
        with mock.patch.object(yt_mod, "resolve_url_entries", return_value=[fake_entry]):
            add_yt = self.client.post(
                "/api/youtube/add",
                json={
                    "url": "https://www.youtube.com/watch?v=5fkGxjPul5I",
                    "mode": "enqueue",
                    "tags": ["Carnatic", "Morning"],
                },
            )
            self.assertEqual(add_yt.status_code, 200)
            added_item = add_yt.json()["items"][0]
            self.assertEqual(added_item["media_key"], "yt:5fkGxjPul5I")
            self.assertEqual(
                {t["name"] for t in added_item["tags"]}, {"Carnatic", "Morning"}
            )

        # Queue reflects tags
        q_items = self.client.get("/api/youtube/queue").json()["items"]
        self.assertEqual({t["name"] for t in q_items[0]["tags"]}, {"Carnatic", "Morning"})

        # Cached MP3s reflect same tags & support ?tag= filtering
        cache_filtered = self.client.get(
            "/api/youtube/cache", params={"tag": "carnatic"}
        ).json()
        self.assertEqual(cache_filtered["filtered_tracks"], 1)
        self.assertEqual(cache_filtered["tracks"][0]["video_id"], "5fkGxjPul5I")
        self.assertEqual(
            {t["name"] for t in cache_filtered["tracks"][0]["tags"]},
            {"Carnatic", "Morning"},
        )

        # Saved playlist items also inherit tags automatically
        pl = self.client.post("/api/youtube/playlists", json={"name": "Tagged Mix"}).json()["playlist"]
        self.client.post(
            f"/api/youtube/playlists/{pl['id']}/items",
            json={
                "source_type": "cached",
                "source": str(self.mp3_b),
                "title": "Raghuvamsa",
                "uploader": "TN Krishnan",
                "video_id": "5fkGxjPul5I",
            },
        )
        pl_detail = self.client.get(f"/api/youtube/playlists/{pl['id']}").json()["playlist"]
        self.assertEqual(
            {t["name"] for t in pl_detail["items"][0]["tags"]}, {"Carnatic", "Morning"}
        )

        # 3. Bulk-assign tag to cached tracks
        bulk = self.client.post(
            "/api/tags/bulk-assign",
            json={
                "tags": ["Favorites"],
                "items": [
                    {
                        "source_type": "cached",
                        "source": str(self.mp3_a),
                        "local_path": str(self.mp3_a),
                        "title": "Karabuu",
                        "uploader": "Anand Audio",
                        "video_id": "niW4eQ6aASI",
                    },
                    {
                        "source_type": "cached",
                        "source": str(self.mp3_b),
                        "local_path": str(self.mp3_b),
                        "title": "Raghuvamsa",
                        "uploader": "TN Krishnan",
                        "video_id": "5fkGxjPul5I",
                    },
                ],
            },
        )
        self.assertEqual(bulk.status_code, 200)
        self.assertEqual(bulk.json()["count"], 2)

        # 4. Local file upload with tags + browse filtering + unassign
        up = self.client.post(
            "/api/local/upload",
            files={"file": ("lullaby.mp3", b"ID3-local-bytes", "audio/mpeg")},
            data={"tags": "Bedtime, Kids"},
        )
        self.assertEqual(up.status_code, 200)
        up_file = up.json()["file"]
        self.assertEqual({t["name"] for t in up_file["tags"]}, {"Bedtime", "Kids"})

        local_filtered = self.client.get(
            "/api/local/browse",
            params={"path": str(self.data_dir / "uploads"), "tag": "bedtime"},
        ).json()
        self.assertEqual(local_filtered["file_count"], 1)
        self.assertEqual(local_filtered["files"][0]["name"], up_file["name"])

        local_miss = self.client.get(
            "/api/local/browse",
            params={"path": str(self.data_dir / "uploads"), "tag": "Carnatic"},
        ).json()
        self.assertEqual(local_miss["file_count"], 0)

        # Remove one tag from uploaded local file
        unassign = self.client.post(
            "/api/tags/unassign",
            json={"media_key": up_file["media_key"], "tag_name": "Kids"},
        )
        self.assertEqual(unassign.status_code, 200)
        self.assertTrue(unassign.json()["removed"])
        self.assertEqual([t["name"] for t in unassign.json()["tags"]], ["Bedtime"])

        # 5. Query tagged media across all sources & play by tag
        all_favs = self.client.get(
            "/api/tags/items", params={"tags": "Favorites,Bedtime", "match": "any"}
        ).json()
        self.assertEqual(all_favs["count"], 3)

        strict_match = self.client.get(
            "/api/tags/items", params={"tags": "Favorites,Carnatic", "match": "all"}
        ).json()
        self.assertEqual(strict_match["count"], 1)
        self.assertEqual(strict_match["items"][0]["video_id"], "5fkGxjPul5I")

        # Play all tracks for tag 'Favorites'
        tags_list = self.client.get("/api/tags").json()["tags"]
        fav_tag = next(t for t in tags_list if t["name"] == "Favorites")
        play_tag = self.client.post(
            f"/api/tags/{fav_tag['id']}/play",
            json={"replace_queue": True, "shuffle": False, "start_playback": False},
        )
        self.assertEqual(play_tag.status_code, 200)
        self.assertEqual(play_tag.json()["enqueued_count"], 2)

        # Deleting uploaded local file cleans up its file: tag entry
        del_up = self.client.delete(
            "/api/local/upload", params={"file_path": up_file["path"]}
        )
        self.assertEqual(del_up.status_code, 200)
        bedtime_items = self.client.get(
            "/api/tags/items", params={"tag": "Bedtime"}
        ).json()
        self.assertEqual(bedtime_items["count"], 0)

        # Global tag deletion cascades cleanly
        del_tag = self.client.delete(f"/api/tags/{tag_carnatic['id']}")
        self.assertEqual(del_tag.status_code, 200)
        after_del = self.client.get(
            "/api/tags/items", params={"tag": "Carnatic"}
        ).json()
        self.assertEqual(after_del["count"], 0)


class TestVaaniSystemdCtl(unittest.TestCase):
    """Tests for systemd unit template rendering in ./vaani-ctl."""

    def test_render_unit_contains_venv_server_and_restart_always(self) -> None:
        ctl_path = REPO_ROOT / "vaani-ctl"
        loader = importlib.machinery.SourceFileLoader("vaani_ctl", str(ctl_path))
        spec = importlib.util.spec_from_loader("vaani_ctl", loader)
        assert spec is not None
        ctl = importlib.util.module_from_spec(spec)
        loader.exec_module(ctl)

        unit = ctl.render_unit(host="0.0.0.0", port=8169)
        self.assertIn("ExecStart=", unit)
        self.assertIn("-m vaani.server", unit)
        self.assertIn("Restart=always", unit)
        self.assertIn("WantedBy=default.target", unit)
        self.assertIn("VAANI_PORT=8169", unit)
        self.assertNotIn("__REPO_ROOT__", unit)
        self.assertNotIn("__PYTHON_BIN__", unit)


if __name__ == "__main__":
    unittest.main()
