"""Atomic configuration management for ``config.json``.

All WebUI configuration changes write directly back to ``config.json`` via
temp-file replacement so background workers immediately see updates without
requiring manual restarts.
"""

from __future__ import annotations

import copy
import os
import threading
from pathlib import Path
from typing import Any, Callable

from vaani.core import audio_backend as audio_mod
from vaani.core import home_assistant as ha_mod


class ConfigService:
    """Thread-safe reader/writer for vaani's ``config.json``."""

    def __init__(self, config_path: Path) -> None:
        self.config_path = Path(config_path).resolve()
        self._lock = threading.RLock()
        self._on_save_callbacks: list[Callable[[str], None]] = []

    def add_on_save_callback(self, fn: Callable[[str], None]) -> None:
        with self._lock:
            self._on_save_callbacks.append(fn)

    def _notify_saved(self, section: str) -> None:
        for cb in list(self._on_save_callbacks):
            try:
                cb(section)
            except Exception:  # noqa: BLE001
                pass

    def load(self) -> dict[str, Any]:
        with self._lock:
            return ha_mod.load_config(self.config_path)

    def save(self, cfg: dict[str, Any], *, section: str = "general") -> dict[str, Any]:
        with self._lock:
            ha_mod.save_json_file(self.config_path, cfg)
            snapshot = copy.deepcopy(cfg)
        self._notify_saved(section)
        return snapshot

    def get_sanitized(self) -> dict[str, Any]:
        """Return config with HA token masked (never exposing raw secret to browser)."""
        cfg = self.load()
        out = copy.deepcopy(cfg)
        ha = out.setdefault("home_assistant", {})
        env_name = str(ha.get("token_env", "HA_TOKEN") or "HA_TOKEN")
        env_set = bool(os.environ.get(env_name, "").strip())
        raw_token = str(ha.get("token", "") or "").strip()
        ha["token_configured"] = bool(env_set or raw_token)
        ha["token_from_env"] = env_set
        ha["token_masked"] = (
            f"{raw_token[:6]}...{raw_token[-4:]}"
            if len(raw_token) > 12
            else ("***" if raw_token else "")
        )
        # Never send the raw long-lived token back over HTTP JSON
        ha["token"] = ""
        return out

    def update_youtube_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            cfg = self.load()
            audio = cfg.setdefault("audio", {})
            yt = audio.setdefault("youtube", {})

            if updates.get("cache_dir") is not None:
                cleaned = str(updates["cache_dir"]).strip()
                if not cleaned:
                    raise ValueError("cache_dir cannot be empty.")
                yt["cache_dir"] = cleaned
            if updates.get("audio_quality") is not None:
                yt["audio_quality"] = str(updates["audio_quality"]).strip()
            if updates.get("embed_thumbnail") is not None:
                yt["embed_thumbnail"] = bool(updates["embed_thumbnail"])
            if updates.get("embed_metadata") is not None:
                yt["embed_metadata"] = bool(updates["embed_metadata"])
            if updates.get("keep_cache") is not None:
                yt["keep_cache"] = bool(updates["keep_cache"])
            if updates.get("clear_max_cache_files"):
                yt["max_cache_files"] = None
            elif updates.get("max_cache_files") is not None:
                yt["max_cache_files"] = int(updates["max_cache_files"])
            if updates.get("download_timeout_seconds") is not None:
                yt["download_timeout_seconds"] = int(updates["download_timeout_seconds"])

            self.save(cfg, section="youtube")
            return copy.deepcopy(yt)

    def update_news_config(
        self,
        *,
        schedule: dict[str, Any] | None = None,
        announcements: dict[str, Any] | None = None,
        news: dict[str, Any] | None = None,
        chimes: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            cfg = self.load()

            if schedule is not None:
                sched_cfg = cfg.setdefault("schedule", {})
                if schedule.get("interval_minutes") is not None:
                    sched_cfg["interval_minutes"] = max(1, int(schedule["interval_minutes"]))
                if "at_minutes" in schedule and schedule["at_minutes"] is not None:
                    cleaned_mins = sorted(
                        {max(0, min(59, int(m))) for m in schedule["at_minutes"]}
                    )
                    sched_cfg["at_minutes"] = cleaned_mins
                if schedule.get("align_to_minute") is not None:
                    sched_cfg["align_to_minute"] = max(
                        0, min(59, int(schedule["align_to_minute"]))
                    )
                if "active_schedules" in schedule and schedule["active_schedules"] is not None:
                    cleaned_blocks = []
                    for blk in schedule["active_schedules"]:
                        if not isinstance(blk, dict):
                            continue
                        b_mins = sorted(
                            {max(0, min(59, int(m))) for m in (blk.get("at_minutes") or [])}
                        )
                        if not b_mins:
                            continue
                        cleaned_blocks.append(
                            {
                                "name": str(blk.get("name", "")).strip(),
                                "start": str(blk.get("start", "06:00")).strip(),
                                "end": str(blk.get("end", "23:00")).strip(),
                                "at_minutes": b_mins,
                            }
                        )
                    sched_cfg["active_schedules"] = cleaned_blocks
                if schedule.get("quiet_hours") is not None:
                    qh = schedule["quiet_hours"]
                    sched_cfg["quiet_hours"] = {
                        "enabled": bool(qh.get("enabled", False)),
                        "after": str(qh.get("after", "08:00:00")).strip() or "08:00:00",
                        "before": str(qh.get("before", "21:00:00")).strip() or "21:00:00",
                    }

            if announcements is not None:
                ann_cfg = cfg.setdefault("announcements", {})
                if announcements.get("announce_time") is not None:
                    ann_cfg["announce_time"] = bool(announcements["announce_time"])
                if announcements.get("announce_next_update") is not None:
                    ann_cfg["announce_next_update"] = bool(
                        announcements["announce_next_update"]
                    )
                if announcements.get("selection_mode") is not None:
                    ann_cfg["selection_mode"] = str(announcements["selection_mode"])
                if announcements.get("pool") is not None:
                    ann_cfg["pool"] = [
                        str(m).strip() for m in announcements["pool"] if str(m).strip()
                    ]

            if news is not None:
                news_cfg = cfg.setdefault("news", {})
                for key in (
                    "stories_per_play",
                    "max_chars",
                    "max_cached_stories",
                    "timeout_seconds",
                ):
                    if news.get(key) is not None:
                        news_cfg[key] = int(news[key])
                for key in ("pause_between_stories_seconds", "cache_refresh_hours"):
                    if news.get(key) is not None:
                        news_cfg[key] = float(news[key])
                if news.get("shuffle_stories") is not None:
                    news_cfg["shuffle_stories"] = bool(news["shuffle_stories"])
                for text_key in ("intro_text", "outro_text"):
                    if news.get(text_key) is not None:
                        val = news[text_key]
                        if isinstance(val, list):
                            news_cfg[text_key] = [
                                str(item).strip() for item in val if str(item).strip()
                            ]
                        else:
                            lines = [
                                ln.strip() for ln in str(val).splitlines() if ln.strip()
                            ]
                            news_cfg[text_key] = lines
                if news.get("feeds") is not None:
                    news_cfg["feeds"] = [
                        str(f).strip() for f in news["feeds"] if str(f).strip()
                    ]

            if chimes is not None:
                chimes_cfg = cfg.setdefault("chimes", {})
                if chimes.get("enabled") is not None:
                    chimes_cfg["enabled"] = bool(chimes["enabled"])
                if chimes.get("sound") is not None:
                    chimes_cfg["sound"] = str(chimes["sound"]).strip()
                if chimes.get("speech_rate") is not None:
                    chimes_cfg["speech_rate"] = ha_mod.normalize_speech_rate(
                        chimes["speech_rate"]
                    )
                for key in ("before_intro", "before_outro", "after_outro"):
                    if chimes.get(key) is not None:
                        chimes_cfg[key] = max(0, int(chimes[key]))
                for key in (
                    "chime_duration_seconds",
                    "min_call_gap_seconds",
                    "speech_words_per_second",
                    "speech_buffer_seconds",
                ):
                    if chimes.get(key) is not None:
                        chimes_cfg[key] = float(chimes[key])

            self.save(cfg, section="news")
            return self.get_sanitized()

    def update_audio_and_global_config(
        self,
        *,
        backend: str | None = None,
        bluetooth: dict[str, Any] | None = None,
        home_assistant: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            cfg = self.load()

            if backend is not None:
                audio = cfg.setdefault("audio", {})
                audio["backend"] = backend

            if bluetooth is not None:
                audio = cfg.setdefault("audio", {})
                bt = audio.setdefault("bluetooth", {})
                if bluetooth.get("mac_address") is not None:
                    raw_mac = str(bluetooth["mac_address"]).strip()
                    if raw_mac:
                        bt["mac_address"] = audio_mod.normalize_mac(raw_mac)
                    else:
                        bt["mac_address"] = ""
                if bluetooth.get("device_name") is not None:
                    bt["device_name"] = str(bluetooth["device_name"]).strip()
                for key in ("auto_connect", "disconnect_after", "restore_default_sink"):
                    if bluetooth.get(key) is not None:
                        bt[key] = bool(bluetooth[key])
                for key in (
                    "connect_timeout_seconds",
                    "sink_wait_seconds",
                    "post_connect_delay_seconds",
                ):
                    if bluetooth.get(key) is not None:
                        bt[key] = float(bluetooth[key])
                if bluetooth.get("connect_retries") is not None:
                    bt["connect_retries"] = max(1, int(bluetooth["connect_retries"]))
                if bluetooth.get("clear_sink_volume"):
                    bt["sink_volume_percent"] = None
                elif bluetooth.get("sink_volume_percent") is not None:
                    bt["sink_volume_percent"] = max(
                        0, min(150, int(bluetooth["sink_volume_percent"]))
                    )
                if bluetooth.get("alexa_connect_command") is not None:
                    bt["alexa_connect_command"] = str(
                        bluetooth["alexa_connect_command"]
                    ).strip()

            if home_assistant is not None:
                ha = cfg.setdefault("home_assistant", {})
                for key in (
                    "url",
                    "token_env",
                    "device_id",
                    "announce_entity",
                    "speak_entity",
                    "media_player_entity",
                ):
                    if home_assistant.get(key) is not None:
                        ha[key] = str(home_assistant[key]).strip()
                # Only update token if a non-empty value was explicitly provided
                if home_assistant.get("token") is not None:
                    new_token = str(home_assistant["token"]).strip()
                    if new_token:
                        ha["token"] = new_token
                if home_assistant.get("clear_volume_level"):
                    ha["volume_level"] = None
                elif home_assistant.get("volume_level") is not None:
                    ha["volume_level"] = max(
                        0.0, min(1.0, float(home_assistant["volume_level"]))
                    )

            self.save(cfg, section="audio_global")
            return self.get_sanitized()
