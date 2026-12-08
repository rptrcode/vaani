"""In-process Kids Science News scheduler, RSS feed tester, and custom TTS service.

Runs inside the unified ``vaani`` service (no external PID files or subprocess
daemons). Persists its enabled/disabled state in SQLite ``ui_settings`` so the
scheduler automatically resumes on boot when enabled.
"""

from __future__ import annotations

import contextlib
import logging
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, TYPE_CHECKING

from vaani.core import home_assistant as ha_mod
from vaani.core import rss_feeds as news_mod
from vaani.db import Database
from vaani.services.config_service import ConfigService

if TYPE_CHECKING:
    from vaani.services.queue_worker import QueueWorker

LOG = logging.getLogger(__name__)


class NewsScheduler:
    """In-process background daemon thread & controller for Kids Science News."""

    def __init__(
        self,
        db: Database,
        config_service: ConfigService,
        data_dir: Path,
        *,
        queue_worker: "QueueWorker | None" = None,
        auto_start: bool = False,
    ) -> None:
        self.db = db
        self.config_service = config_service
        self.data_dir = Path(data_dir).resolve()
        self.queue_worker = queue_worker

        self._lock = threading.RLock()
        self._wakeup = threading.Event()
        self._shutdown = threading.Event()
        self._play_now_flag = False
        self._last_error = ""
        self._thread: threading.Thread | None = None

        if auto_start:
            self.start_thread()

    def _pause_playback(self, reason: str):
        if self.queue_worker is not None:
            return self.queue_worker.pause_for_announcement(reason)
        return contextlib.nullcontext(False)

    # ------------------------------------------------------------------
    # Thread Lifecycle (Managed by FastAPI Lifespan)
    # ------------------------------------------------------------------

    def start_thread(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._shutdown.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="vaani-news-scheduler",
                daemon=True,
            )
            self._thread.start()

    def shutdown(self) -> None:
        self._shutdown.set()
        self._wakeup.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def reload_schedule(self) -> None:
        """Wake the scheduler thread so edited schedule/quiet_hours apply immediately."""
        self._wakeup.set()

    def is_enabled(self) -> bool:
        ui = self.db.get_ui_settings()
        return bool(ui.get("news_scheduler_enabled", True))

    def is_running(self) -> bool:
        return (
            self.is_enabled()
            and self._thread is not None
            and self._thread.is_alive()
            and not self._shutdown.is_set()
        )

    def _run_loop(self) -> None:
        LOG.info("NewsScheduler background loop started.")
        while not self._shutdown.is_set():
            if not self.is_enabled():
                self._wakeup.wait(timeout=2.0)
                self._wakeup.clear()
                continue

            with self._lock:
                immediate = self._play_now_flag
                self._play_now_flag = False

            try:
                cfg = self.config_service.load()
                if not ha_mod.resolve_token(cfg):
                    self._last_error = "Home Assistant token not configured."
                    self._wakeup.wait(timeout=15.0)
                    self._wakeup.clear()
                    continue
                self._last_error = ""

                if not immediate:
                    sched = cfg.get("schedule", {}) or {}
                    wait_seconds = ha_mod.seconds_until_next_run(sched)
                    deadline = time.monotonic() + wait_seconds
                    while not self._shutdown.is_set() and self.is_enabled():
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        if self._wakeup.wait(timeout=min(1.0, remaining)):
                            self._wakeup.clear()
                            # Schedule reloaded or immediate play requested; recalculate
                            break
                    else:
                        continue

                    if self._shutdown.is_set() or not self.is_enabled():
                        continue
                    with self._lock:
                        if self._play_now_flag:
                            continue
                    if time.monotonic() < deadline - 0.5:
                        # Woken early due to config reload; recalculate next slot
                        continue

                # Reload config fresh right before playing
                cfg = self.config_service.load()
                if not immediate and not ha_mod.is_within_allowed_hours(
                    cfg.get("schedule", {}) or {}
                ):
                    LOG.info("Outside quiet_hours window; skipping news cycle.")
                    continue

                with self._pause_playback("scheduled news") as was_playing:
                    batch = ha_mod.play_once(
                        config_path=self.config_service.config_path,
                        data_dir=self.data_dir,
                        wait_for_completion=was_playing,
                    )
                self.db.add_history(
                    "news",
                    f"Scheduled news ({len(batch.get('titles', []))} stories)",
                    status="completed",
                    details=batch.get("announcement") or "",
                )
                LOG.info(
                    "Played scheduled news: %d stories (%d remaining).",
                    len(batch.get("titles", [])),
                    batch.get("remaining_in_cycle", 0),
                )
            except Exception as exc:  # noqa: BLE001
                self._last_error = str(exc)
                LOG.exception("Scheduled news playback failed: %s", exc)
                self._wakeup.wait(timeout=10.0)
                self._wakeup.clear()

        LOG.info("NewsScheduler background loop exited.")

    # ------------------------------------------------------------------
    # Public WebUI Controls
    # ------------------------------------------------------------------

    def get_status(self, include_stories: bool = True) -> dict[str, Any]:
        paths = ha_mod.data_paths(self.data_dir)
        cfg = self.config_service.load()
        sanitized = self.config_service.get_sanitized()
        cache = ha_mod.load_json_file(paths["cache"], {})
        state = ha_mod.load_json_file(paths["state"], {})

        stories = cache.get("stories", [])
        total = len(stories)
        cursor = int(state.get("story_cursor", 0)) % total if total else 0
        remaining = total - cursor if total else 0

        sched_cfg = cfg.get("schedule", {}) or {}
        ann_cfg = cfg.get("announcements", {}) or {}
        pool = ann_cfg.get("pool", []) or []
        ann_idx = int(state.get("announcement_index", 0)) % len(pool) if pool else 0
        next_announcement = (
            ha_mod.render_schedule_template(str(pool[ann_idx]), sched_cfg)
            if pool
            else ""
        )

        now_ist = datetime.now(ha_mod.IST_TZ)
        wait_secs = ha_mod.seconds_until_next_run(sched_cfg, now=now_ist)
        next_run_dt = now_ist + timedelta(seconds=wait_secs)

        enabled = self.is_enabled()
        running = self.is_running()

        payload: dict[str, Any] = {
            "daemon_running": enabled,
            "thread_alive": running,
            "daemon_pid": os.getpid() if enabled else None,
            "last_error": self._last_error,
            "token_configured": bool(ha_mod.resolve_token(cfg)),
            "within_allowed_hours": ha_mod.is_within_allowed_hours(sched_cfg),
            "next_run_ist": next_run_dt.strftime("%Y-%m-%d %I:%M:%S %p IST"),
            "next_run_in_seconds": int(round(wait_secs)),
            "next_update_spoken": ha_mod.format_next_update_ist(sched_cfg, now=now_ist),
            "cache_fetched_at": ha_mod.format_ist_timestamp(cache.get("fetched_at")),
            "cache_fetched_at_raw": cache.get("fetched_at"),
            "cache_errors": cache.get("errors", []),
            "cached_total": total,
            "story_cursor": cursor,
            "remaining_in_cycle": remaining,
            "last_played_at": ha_mod.format_ist_timestamp(state.get("last_played_at")),
            "next_announcement": next_announcement,
            "announcement_index": ann_idx,
            "rendered_pool": [
                ha_mod.render_schedule_template(str(m), sched_cfg) for m in pool
            ],
            "config": {
                "schedule": sanitized.get("schedule", {}),
                "announcements": sanitized.get("announcements", {}),
                "news": sanitized.get("news", {}),
                "chimes": sanitized.get("chimes", {}),
            },
        }
        if include_stories:
            per_play = int(cfg.get("news", {}).get("stories_per_play", 3))
            payload["stories"] = [
                {
                    "index": idx,
                    "is_next": cursor <= idx < cursor + per_play,
                    "title": s.get("title", ""),
                    "summary": s.get("summary", ""),
                    "source": s.get("source", ""),
                    "link": s.get("link", ""),
                }
                for idx, s in enumerate(stories)
            ]
        return payload

    def start_daemon(self, *, play_immediately: bool = False) -> dict[str, Any]:
        cfg = self.config_service.load()
        if not ha_mod.resolve_token(cfg):
            raise RuntimeError(
                "Home Assistant token is not configured. Configure it under Local Files & Settings."
            )
        was_enabled = self.is_enabled()
        self.db.set_ui_settings({"news_scheduler_enabled": True})
        self.start_thread()
        with self._lock:
            if play_immediately:
                self._play_now_flag = True
        self._wakeup.set()
        return {
            "already_running": was_enabled and not play_immediately,
            "pid": os.getpid(),
            "message": (
                "News scheduler enabled & triggered immediate playback."
                if play_immediately
                else "News scheduler enabled in background service."
            ),
        }

    def stop_daemon(self) -> dict[str, Any]:
        was_enabled = self.is_enabled()
        self.db.set_ui_settings({"news_scheduler_enabled": False})
        self._wakeup.set()
        return {
            "was_running": was_enabled,
            "pid": None,
            "message": "News scheduler paused/stopped.",
        }

    def fetch_feeds(self) -> dict[str, Any]:
        cfg = self.config_service.load()
        result = ha_mod.fetch_and_cache_news(cfg, self.data_dir)
        self.db.add_history(
            "news",
            f"Fetched {result['count']} science stories",
            status="completed" if result["count"] > 0 else "failed",
            details="; ".join(result.get("errors", []))[:300],
        )
        return result

    def test_feed(self, url: str, timeout_seconds: int = 10) -> dict[str, Any]:
        cleaned = url.strip()
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("Feed URL must start with http:// or https://")
        items = news_mod.fetch_feed(cleaned, timeout=timeout_seconds)
        return {
            "url": cleaned,
            "ok": True,
            "story_count": len(items),
            "source": items[0].source if items else cleaned,
            "sample_titles": [it.title for it in items[:5]],
        }

    def play_now(
        self,
        *,
        dry_run: bool = False,
        skip_announcement: bool = False,
        no_chimes: bool = False,
        chimes_before: int | None = None,
        chimes_before_outro: int | None = None,
        chimes_after: int | None = None,
        sound: str | None = None,
    ) -> dict[str, Any]:
        chime_overrides: dict[str, Any] = {}
        if no_chimes:
            chime_overrides["enabled"] = False
        if chimes_before is not None:
            chime_overrides["before_intro"] = max(0, int(chimes_before))
        if chimes_before_outro is not None:
            chime_overrides["before_outro"] = max(0, int(chimes_before_outro))
        if chimes_after is not None:
            chime_overrides["after_outro"] = max(0, int(chimes_after))
        if sound:
            chime_overrides["sound"] = sound.strip()

        paths = ha_mod.data_paths(self.data_dir)
        state_existed = paths["state"].exists()
        saved_state = (
            paths["state"].read_text(encoding="utf-8")
            if (dry_run and state_existed)
            else None
        )

        try:
            pause_ctx = (
                contextlib.nullcontext(False)
                if dry_run
                else self._pause_playback("science news")
            )
            with pause_ctx as was_playing:
                batch = ha_mod.play_once(
                    config_path=self.config_service.config_path,
                    data_dir=self.data_dir,
                    dry_run=dry_run,
                    skip_announcement=skip_announcement,
                    chime_overrides=chime_overrides or None,
                    wait_for_completion=was_playing,
                )
        finally:
            if dry_run:
                if state_existed and saved_state is not None:
                    paths["state"].write_text(saved_state, encoding="utf-8")
                elif not state_existed:
                    paths["state"].unlink(missing_ok=True)

        if not dry_run:
            self.db.add_history(
                "news",
                f"Played {len(batch.get('titles', []))} news stories",
                status="completed",
                details=batch.get("announcement") or "",
            )
        return batch

    def speak_custom(
        self,
        *,
        text: str,
        dry_run: bool = False,
        chimes_before: int = 0,
        chimes_after: int = 0,
        sound: str | None = None,
    ) -> dict[str, Any]:
        pause_ctx = (
            contextlib.nullcontext(False)
            if dry_run
            else self._pause_playback("announcement")
        )
        with pause_ctx as was_playing:
            result = ha_mod.speak_custom_text(
                config_path=self.config_service.config_path,
                text=text,
                dry_run=dry_run,
                chimes_before=chimes_before,
                chimes_after=chimes_after,
                sound=sound or None,
                wait_for_completion=was_playing,
            )
        if not dry_run:
            self.db.add_history(
                "tts",
                result["text"][:140],
                status="completed",
                details=f"chimes_before={result['chimes_before']}, chimes_after={result['chimes_after']}",
            )
        return result

    def reset_story_cursor(self) -> dict[str, Any]:
        paths = ha_mod.data_paths(self.data_dir)
        state = ha_mod.load_json_file(paths["state"], {})
        state["story_cursor"] = 0
        ha_mod.save_json_file(paths["state"], state)
        return {"story_cursor": 0, "message": "Story cycle cursor reset to 0."}
