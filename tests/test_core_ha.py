"""Unit tests for vaani.core.home_assistant (HA client, news playback, scheduling)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from vaani.core import home_assistant as ha_mod  # noqa: E402
from vaani.core import rss_feeds as news_mod  # noqa: E402


def _make_sample_items(n: int = 8) -> list[news_mod.NewsItem]:
    return [
        news_mod.NewsItem(
            title=f"Science Discovery Number {i}",
            summary=f"Scientists learned something awesome about topic {i}.",
            link=f"https://example.org/story-{i}",
            source="Test Science Feed",
        )
        for i in range(1, n + 1)
    ]


class TestHomeAssistantCore(unittest.TestCase):
    def test_fetch_caches_and_plays_3_stories_per_hour_with_rotating_announcements(self) -> None:
        cfg = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg["news"]["stories_per_play"] = 3
        cfg["news"]["shuffle_stories"] = False
        cfg["announcements"]["pool"] = ["Msg A!", "Msg B!", "Msg C!"]
        cfg["announcements"]["selection_mode"] = "rotate"

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cfg_path = tmp / "config.json"
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
            data_dir = tmp / "data"

            with mock.patch.object(
                news_mod, "fetch_feed", return_value=_make_sample_items(8)
            ):
                cached = ha_mod.fetch_and_cache_news(cfg, data_dir)

            self.assertEqual(cached["count"], 8)

            with mock.patch.object(
                news_mod, "fetch_feed", side_effect=AssertionError("Should use cache!")
            ):
                b1 = ha_mod.play_once(cfg_path, data_dir, dry_run=True)
                b2 = ha_mod.play_once(cfg_path, data_dir, dry_run=True)
                b3 = ha_mod.play_once(cfg_path, data_dir, dry_run=True)

            self.assertEqual(b1["announcement"], "Msg A!")
            self.assertEqual(b2["announcement"], "Msg B!")
            self.assertEqual(b3["announcement"], "Msg C!")

            self.assertEqual(
                b1["titles"],
                [
                    "Science Discovery Number 1",
                    "Science Discovery Number 2",
                    "Science Discovery Number 3",
                ],
            )
            self.assertEqual(
                b2["titles"],
                [
                    "Science Discovery Number 4",
                    "Science Discovery Number 5",
                    "Science Discovery Number 6",
                ],
            )
            self.assertEqual(
                b3["titles"],
                [
                    "Science Discovery Number 7",
                    "Science Discovery Number 8",
                    "Science Discovery Number 1",
                ],
            )

    def test_play_once_with_configurable_chimes_and_pauses(self) -> None:
        cfg = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg["home_assistant"]["token"] = "test-token"
        cfg["home_assistant"]["volume_level"] = 0.5
        cfg["chimes"]["enabled"] = True
        cfg["chimes"]["before_intro"] = 1
        cfg["chimes"]["before_outro"] = 1
        cfg["chimes"]["after_outro"] = 2
        cfg["news"]["stories_per_play"] = 3
        cfg["news"]["pause_between_stories_seconds"] = 2
        cfg["announcements"]["pool"] = ["Hello young scientists!"]

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cfg_path = tmp / "config.json"
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
            data_dir = tmp / "data"

            with mock.patch.object(
                news_mod, "fetch_feed", return_value=_make_sample_items(5)
            ):
                ha_mod.fetch_and_cache_news(cfg, data_dir)

            events: list[str] = []

            def fake_call_service(self, domain, service, payload):
                events.append(f"{domain}.{service}")
                return {}

            def fake_sleep(sec):
                self.assertGreaterEqual(sec, 1.5)
                events.append(f"sleep({sec})")

            with mock.patch.object(
                ha_mod.HomeAssistantClient, "call_service", fake_call_service
            ):
                ha_mod.play_once(
                    cfg_path,
                    data_dir,
                    dry_run=False,
                    sleep_fn=fake_sleep,
                )

            action_only = [e for e in events if not e.startswith("sleep(")]
            self.assertEqual(
                action_only,
                [
                    "media_player.volume_set",
                    "alexa_devices.send_sound",
                    "notify.send_message",
                    "notify.send_message",
                    "notify.send_message",
                    "alexa_devices.send_sound",
                    "notify.send_message",
                    "alexa_devices.send_sound",
                    "alexa_devices.send_sound",
                ],
            )
            for prev, curr in zip(events, events[1:]):
                self.assertFalse(
                    not prev.startswith("sleep(") and not curr.startswith("sleep("),
                    f"Back-to-back calls without pause: {prev} -> {curr}",
                )

    def test_play_once_with_chimes_disabled_uses_announce_then_speak(self) -> None:
        cfg = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg["home_assistant"]["token"] = "test-token"
        cfg["home_assistant"]["volume_level"] = None
        cfg["chimes"]["enabled"] = False
        cfg["news"]["pause_between_stories_seconds"] = 0
        cfg["announcements"]["pool"] = ["Hello young scientists!"]

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cfg_path = tmp / "config.json"
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
            data_dir = tmp / "data"

            with mock.patch.object(
                news_mod, "fetch_feed", return_value=_make_sample_items(5)
            ):
                ha_mod.fetch_and_cache_news(cfg, data_dir)

            calls: list[tuple[str, str, dict]] = []

            def fake_call_service(self, domain, service, payload):
                calls.append((domain, service, payload))
                return {}

            sleeps: list[float] = []
            with mock.patch.object(
                ha_mod.HomeAssistantClient, "call_service", fake_call_service
            ):
                ha_mod.play_once(
                    cfg_path,
                    data_dir,
                    dry_run=False,
                    sleep_fn=sleeps.append,
                )

            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][2]["entity_id"], cfg["home_assistant"]["announce_entity"])
            self.assertEqual(calls[0][2]["message"], "Hello young scientists!")
            self.assertEqual(len(sleeps), 1)
            self.assertEqual(calls[1][2]["entity_id"], cfg["home_assistant"]["speak_entity"])

    def test_cache_staleness_check(self) -> None:
        fresh = {
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "stories": [{"title": "A"}],
        }
        old = {
            "fetched_at": (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(),
            "stories": [{"title": "A"}],
        }
        self.assertFalse(ha_mod.is_cache_stale(fresh, refresh_hours=24))
        self.assertTrue(ha_mod.is_cache_stale(old, refresh_hours=24))
        self.assertTrue(ha_mod.is_cache_stale({}, refresh_hours=24))

    def test_quiet_hours_window(self) -> None:
        sched = {
            "quiet_hours": {"enabled": True, "after": "08:00:00", "before": "21:00:00"}
        }
        self.assertTrue(
            ha_mod.is_within_allowed_hours(sched, now=datetime(2026, 12, 5, 14, 0, 0))
        )
        self.assertFalse(
            ha_mod.is_within_allowed_hours(sched, now=datetime(2026, 12, 5, 22, 30, 0))
        )

    def test_seconds_until_next_run_hourly_aligned(self) -> None:
        sched = {"interval_minutes": 60, "align_to_minute": 0}
        now = datetime(2026, 12, 5, 14, 15, 0)
        self.assertEqual(ha_mod.seconds_until_next_run(sched, now=now), 45 * 60)

    def test_seconds_until_next_run_at_minutes_15_and_45(self) -> None:
        sched = {"interval_minutes": 30, "at_minutes": [15, 45]}
        self.assertEqual(
            ha_mod.seconds_until_next_run(sched, now=datetime(2026, 12, 6, 9, 5, 0)),
            10 * 60,
        )
        self.assertEqual(
            ha_mod.seconds_until_next_run(sched, now=datetime(2026, 12, 6, 9, 33, 0)),
            12 * 60,
        )
        self.assertEqual(
            ha_mod.seconds_until_next_run(sched, now=datetime(2026, 12, 6, 9, 45, 0)),
            30 * 60,
        )
        self.assertEqual(
            ha_mod.seconds_until_next_run(sched, now=datetime(2026, 12, 6, 9, 50, 0)),
            25 * 60,
        )

    def test_format_spoken_time_ist_and_announce_time_in_batch(self) -> None:
        self.assertEqual(
            ha_mod.format_spoken_time_ist(datetime(2026, 12, 6, 9, 15, 0, tzinfo=ha_mod.IST_TZ)),
            "The time is 9:15 AM.",
        )
        self.assertEqual(
            ha_mod.format_spoken_time_ist(datetime(2026, 12, 6, 9, 0, 0, tzinfo=ha_mod.IST_TZ)),
            "The time is 9 AM.",
        )
        self.assertEqual(
            ha_mod.format_spoken_time_ist(datetime(2026, 12, 6, 20, 45, 0, tzinfo=ha_mod.IST_TZ)),
            "The time is 8:45 PM.",
        )

        cfg = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg["announcements"]["announce_time"] = True
        cfg["announcements"]["pool"] = ["Hello Alex!"]
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir) / "data"
            with mock.patch.object(
                news_mod, "fetch_feed", return_value=_make_sample_items(3)
            ):
                ha_mod.fetch_and_cache_news(cfg, data_dir)
            with mock.patch.object(
                ha_mod, "format_spoken_time_ist", return_value="The time is 9:45 AM."
            ):
                batch = ha_mod.prepare_next_batch(cfg, data_dir)
        self.assertIn("Hello Alex! The time is 9:45 AM.", batch["story_segments"][0])

    def test_shuffle_stories_shuffles_cache_and_reshuffles_on_wrap(self) -> None:
        cfg = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg["news"]["stories_per_play"] = 3
        cfg["news"]["shuffle_stories"] = True
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir) / "data"
            items = _make_sample_items(10)
            original_order = [it.title for it in items]

            def reverse_shuffle(seq):
                seq.reverse()

            with mock.patch.object(
                news_mod, "fetch_feed", return_value=items
            ), mock.patch.object(ha_mod.random, "shuffle", side_effect=reverse_shuffle):
                cached = ha_mod.fetch_and_cache_news(cfg, data_dir)

            self.assertTrue(cached["shuffled"])
            cached_titles = [s["title"] for s in cached["stories"]]
            self.assertEqual(cached_titles, list(reversed(original_order)))

    def test_announce_next_update_appended_after_outro(self) -> None:
        sched = {"interval_minutes": 30, "at_minutes": [15, 45]}
        self.assertEqual(
            ha_mod.format_next_update_ist(
                sched, now=datetime(2026, 12, 6, 10, 18, 0, tzinfo=ha_mod.IST_TZ)
            ),
            "Next update will be at 10:45 AM.",
        )
        self.assertEqual(
            ha_mod.format_next_update_ist(
                sched, now=datetime(2026, 12, 6, 10, 45, 0, tzinfo=ha_mod.IST_TZ)
            ),
            "Next update will be at 11:15 AM.",
        )

        cfg = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg["announcements"]["announce_next_update"] = True
        cfg["news"]["outro_text"] = "Bye Alex!"
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir) / "data"
            with mock.patch.object(
                news_mod, "fetch_feed", return_value=_make_sample_items(3)
            ):
                ha_mod.fetch_and_cache_news(cfg, data_dir)
            with mock.patch.object(
                ha_mod,
                "format_next_update_ist",
                return_value="Next update will be at 10:45 AM.",
            ):
                batch = ha_mod.prepare_next_batch(cfg, data_dir)
        self.assertEqual(
            batch["outro_message"],
            "Bye Alex! Next update will be at 10:45 AM.",
        )

    def test_intro_and_outro_pools_rotate_each_run(self) -> None:
        cfg = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg["announcements"]["announce_time"] = False
        cfg["announcements"]["announce_next_update"] = False
        cfg["announcements"]["selection_mode"] = "rotate"
        cfg["announcements"]["pool"] = []
        cfg["news"]["stories_per_play"] = 1
        cfg["news"]["shuffle_stories"] = False
        cfg["news"]["intro_text"] = ["Intro One.", "Intro Two."]
        cfg["news"]["outro_text"] = ["Outro One!", "Outro Two!"]

        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = Path(tmpdir) / "data"
            with mock.patch.object(
                news_mod, "fetch_feed", return_value=_make_sample_items(3)
            ):
                ha_mod.fetch_and_cache_news(cfg, data_dir)

            b1 = ha_mod.prepare_next_batch(cfg, data_dir)
            b2 = ha_mod.prepare_next_batch(cfg, data_dir)
            b3 = ha_mod.prepare_next_batch(cfg, data_dir)

        self.assertTrue(b1["story_segments"][0].startswith("Intro One."))
        self.assertTrue(b2["story_segments"][0].startswith("Intro Two."))
        self.assertTrue(b3["story_segments"][0].startswith("Intro One."))
        self.assertEqual(b1["outro_message"], "Outro One!")
        self.assertEqual(b2["outro_message"], "Outro Two!")
        self.assertEqual(b3["outro_message"], "Outro One!")

    def test_multi_window_schedule_and_sleep_mode(self) -> None:
        sched = {
            "interval_minutes": 30,
            "at_minutes": [15, 45],
            "active_schedules": [
                {"name": "Morning", "start": "06:00", "end": "10:00", "at_minutes": [15, 45]},
                {"name": "Daytime", "start": "10:00", "end": "19:00", "at_minutes": [0]},
                {"name": "Evening", "start": "19:00", "end": "23:00", "at_minutes": [15, 45]},
            ],
            "quiet_hours": {"enabled": False, "after": "06:00:00", "before": "23:00:00"},
        }

        # Sleep mode (11 PM - 6 AM): disallowed, next run is 6:15 AM
        t_sleep = datetime(2026, 12, 7, 23, 5, 0, tzinfo=ha_mod.IST_TZ)
        self.assertFalse(ha_mod.is_within_allowed_hours(sched, now=t_sleep))
        self.assertEqual(
            ha_mod.format_next_update_ist(sched, now=t_sleep),
            "Next update will be at 6:15 AM.",
        )

        # Last evening slot (10:45 PM): next update skips overnight to 6:15 AM
        t_last_eve = datetime(2026, 12, 7, 22, 45, 0, tzinfo=ha_mod.IST_TZ)
        self.assertTrue(ha_mod.is_within_allowed_hours(sched, now=t_last_eve))
        self.assertEqual(
            ha_mod.format_next_update_ist(sched, now=t_last_eve),
            "Next update will be at 6:15 AM.",
        )

        # Morning 6:15 AM -> 6:45 AM; 9:45 AM -> 10 AM (daytime hourly)
        self.assertEqual(
            ha_mod.format_next_update_ist(
                sched, now=datetime(2026, 12, 7, 6, 15, 0, tzinfo=ha_mod.IST_TZ)
            ),
            "Next update will be at 6:45 AM.",
        )
        self.assertEqual(
            ha_mod.format_next_update_ist(
                sched, now=datetime(2026, 12, 7, 9, 45, 0, tzinfo=ha_mod.IST_TZ)
            ),
            "Next update will be at 10 AM.",
        )

        # Daytime hourly (10 AM - 7 PM): 10:00 -> 11 AM; 6:00 PM -> 7:15 PM (evening)
        self.assertEqual(
            ha_mod.format_next_update_ist(
                sched, now=datetime(2026, 12, 7, 10, 0, 0, tzinfo=ha_mod.IST_TZ)
            ),
            "Next update will be at 11 AM.",
        )
        self.assertEqual(
            ha_mod.format_next_update_ist(
                sched, now=datetime(2026, 12, 7, 18, 0, 0, tzinfo=ha_mod.IST_TZ)
            ),
            "Next update will be at 7:15 PM.",
        )

        # Dynamic {interval} label adapts per window
        self.assertEqual(
            ha_mod.render_schedule_template(
                "Time for your {interval} news!",
                sched,
                now=datetime(2026, 12, 7, 7, 15, 0, tzinfo=ha_mod.IST_TZ),
            ),
            "Time for your 30-minute news!",
        )
        self.assertEqual(
            ha_mod.render_schedule_template(
                "Time for your {interval} news!",
                sched,
                now=datetime(2026, 12, 7, 12, 0, 0, tzinfo=ha_mod.IST_TZ),
            ),
            "Time for your hourly news!",
        )

    def test_speech_rate_ssml_wrapping_and_duration_scaling(self) -> None:
        self.assertEqual(ha_mod.normalize_speech_rate(85), "85%")
        self.assertEqual(ha_mod.normalize_speech_rate("85%"), "85%")
        self.assertEqual(ha_mod.normalize_speech_rate("slow"), "slow")
        self.assertEqual(ha_mod.normalize_speech_rate(None), "100%")

        self.assertEqual(
            ha_mod.wrap_ssml_speech_rate("Hello Alex!", "85%"),
            '<speak><prosody rate="85%">Hello Alex!</prosody></speak>',
        )
        self.assertEqual(
            ha_mod.wrap_ssml_speech_rate("Hello Alex!", "100%"),
            "Hello Alex!",
        )
        self.assertEqual(
            ha_mod.wrap_ssml_speech_rate("Hello Alex!", "medium"),
            "Hello Alex!",
        )

        # Slower speech rate should increase estimated speaking duration
        sample = " ".join(["science"] * 22)
        dur_100 = ha_mod.estimate_speech_seconds(
            sample, {"speech_words_per_second": 2.2, "speech_buffer_seconds": 3, "speech_rate": "100%"}
        )
        dur_85 = ha_mod.estimate_speech_seconds(
            sample, {"speech_words_per_second": 2.2, "speech_buffer_seconds": 3, "speech_rate": "85%"}
        )
        self.assertGreater(dur_85, dur_100)

    def test_render_schedule_template(self) -> None:
        self.assertEqual(
            ha_mod.render_schedule_template(
                "Time for your {interval} science news!",
                {"interval_minutes": 15},
            ),
            "Time for your 15-minute science news!",
        )
        self.assertEqual(
            ha_mod.render_schedule_template(
                "Time for your {interval} science news!",
                {"interval_minutes": 60},
            ),
            "Time for your hourly science news!",
        )
        self.assertEqual(
            ha_mod.render_schedule_template(
                "Every {interval_minutes} mins ({interval})",
                {"interval_minutes": 120},
            ),
            "Every 120 mins (2-hour)",
        )

    def test_format_ist_timestamp(self) -> None:
        self.assertEqual(ha_mod.format_ist_timestamp(None), "never")
        self.assertEqual(
            ha_mod.format_ist_timestamp("2026-12-05T14:47:31.046361+00:00"),
            "2026-12-05 08:17:31 PM IST",
        )

    def test_speak_custom_text_directly_without_chimes(self) -> None:
        cfg = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg["home_assistant"]["token"] = "test-token"
        cfg["home_assistant"]["volume_level"] = None
        cfg["chimes"]["enabled"] = True

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

            calls: list[tuple[str, str, dict]] = []

            def fake_call_service(self, domain, service, payload):
                calls.append((domain, service, payload))
                return {}

            with mock.patch.object(
                ha_mod.HomeAssistantClient, "call_service", fake_call_service
            ):
                ha_mod.speak_custom_text(
                    cfg_path,
                    "Hey Alex, dinner is ready!",
                    sleep_fn=lambda _s: None,
                )

            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0][0], "notify")
            self.assertEqual(calls[0][1], "send_message")
            self.assertEqual(calls[0][2]["entity_id"], cfg["home_assistant"]["speak_entity"])
            self.assertEqual(
                calls[0][2]["message"],
                '<speak><prosody rate="85%">Hey Alex, dinner is ready!</prosody></speak>',
            )

    def test_speak_custom_text_with_chimes_and_sound(self) -> None:
        cfg = json.loads((REPO_ROOT / "config.example.json").read_text(encoding="utf-8"))
        cfg["home_assistant"]["token"] = "test-token"
        cfg["home_assistant"]["volume_level"] = None

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg_path = Path(tmpdir) / "config.json"
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

            calls: list[tuple[str, str, dict]] = []

            def fake_call_service(self, domain, service, payload):
                calls.append((domain, service, payload))
                return {}

            with mock.patch.object(
                ha_mod.HomeAssistantClient, "call_service", fake_call_service
            ):
                ha_mod.speak_custom_text(
                    cfg_path,
                    "Time for bed!",
                    chimes_before=1,
                    chimes_after=2,
                    sound="bell_02",
                    sleep_fn=lambda _s: None,
                )

            self.assertEqual(
                [(d, s) for d, s, _ in calls],
                [
                    ("alexa_devices", "send_sound"),
                    ("notify", "send_message"),
                    ("alexa_devices", "send_sound"),
                    ("alexa_devices", "send_sound"),
                ],
            )
            self.assertEqual(calls[0][2]["sound"], "bell_02")


if __name__ == "__main__":
    unittest.main()
