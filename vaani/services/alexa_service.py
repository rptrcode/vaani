"""Alexa Echo Control service: text commands, smart switches, weather, alarms, volume, chimes."""

from __future__ import annotations

import contextlib
import re
import time
from typing import Any, TYPE_CHECKING

from vaani.core import home_assistant as ha_mod
from vaani.db import Database
from vaani.services.config_service import ConfigService

if TYPE_CHECKING:
    from vaani.services.queue_worker import QueueWorker

HHMM_24_RE = re.compile(r"^(?P<h>\d{1,2}):(?P<m>\d{2})$")


def format_alexa_time(raw_time: str) -> str:
    """Convert '07:30' / '19:05' into natural Alexa phrasing like '7:30 AM' / '7:05 PM'."""
    cleaned = str(raw_time or "").strip()
    match = HHMM_24_RE.match(cleaned)
    if not match:
        return cleaned
    hour = int(match.group("h"))
    minute = int(match.group("m"))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid time value: {raw_time!r}")
    ampm = "AM" if hour < 12 else "PM"
    hour12 = hour % 12 or 12
    if minute == 0:
        return f"{hour12} {ampm}"
    return f"{hour12}:{minute:02d} {ampm}"


def build_alarm_command(
    *,
    kind: str,
    time_str: str | None = None,
    recurrence: str = "once",
    duration_minutes: int | None = None,
    duration_seconds: int | None = None,
    label: str = "",
) -> str:
    """Construct a clear natural-language Alexa text command for alarm/timer/reminder."""
    clean_label = str(label or "").strip()
    if kind == "timer":
        mins = int(duration_minutes or 0)
        secs = int(duration_seconds or 0)
        if mins <= 0 and secs <= 0:
            raise ValueError("Specify a timer duration greater than 0.")
        parts: list[str] = []
        if mins > 0:
            parts.append(f"{mins} minute" if mins == 1 else f"{mins} minutes")
        if secs > 0:
            parts.append(f"{secs} second" if secs == 1 else f"{secs} seconds")
        dur_phrase = " and ".join(parts)
        if clean_label:
            return f"set a {clean_label} timer for {dur_phrase}"
        return f"set a timer for {dur_phrase}"

    if kind == "reminder":
        if not clean_label:
            raise ValueError("Reminder text/label is required.")
        if time_str and time_str.strip():
            spoken_time = format_alexa_time(time_str)
            return f"remind me at {spoken_time} to {clean_label}"
        mins = int(duration_minutes or 0)
        if mins > 0:
            unit = "minute" if mins == 1 else "minutes"
            return f"remind me in {mins} {unit} to {clean_label}"
        raise ValueError("Provide either a time or minutes from now for a reminder.")

    # Alarm
    if not time_str or not time_str.strip():
        raise ValueError("Alarm time is required (e.g. 07:30).")
    spoken_time = format_alexa_time(time_str)
    rec_phrase = ""
    if recurrence == "every day":
        rec_phrase = "every day "
    elif recurrence == "weekdays":
        rec_phrase = "for weekdays "
    elif recurrence == "weekends":
        rec_phrase = "for weekends "

    if rec_phrase == "every day ":
        cmd = f"set an alarm for {spoken_time} every day"
    elif rec_phrase:
        cmd = f"set an alarm {rec_phrase}at {spoken_time}"
    else:
        cmd = f"set an alarm for {spoken_time}"
    if clean_label:
        cmd = f"{cmd} named {clean_label}"
    return cmd


def build_weather_command(mode: str, location: str = "") -> str:
    loc = str(location or "").strip()
    suffix = f" in {loc}" if loc else ""
    if mode == "today":
        return f"what is the weather today{suffix}"
    if mode == "tomorrow":
        return f"what is the weather forecast for tomorrow{suffix}"
    if mode == "weekend":
        return f"what is the weather forecast for this weekend{suffix}"
    return f"what is the weather{suffix}"


class AlexaService:
    """Sends text commands, volume updates, chimes, and presets to Amazon Echo via HA."""

    def __init__(
        self,
        db: Database,
        config_service: ConfigService,
        *,
        queue_worker: "QueueWorker | None" = None,
    ) -> None:
        self.db = db
        self.config_service = config_service
        self.queue_worker = queue_worker

    def _pause_playback(self, reason: str, *, sleep_fn=None):
        if self.queue_worker is not None:
            return self.queue_worker.pause_for_announcement(reason, sleep_fn=sleep_fn)
        return contextlib.nullcontext(False)

    def _build_client(self, cfg: dict[str, Any]) -> ha_mod.HomeAssistantClient:
        ha_cfg = cfg.get("home_assistant", {}) or {}
        return ha_mod.HomeAssistantClient(
            base_url=str(ha_cfg.get("url", "http://localhost:8123")),
            token=ha_mod.resolve_token(cfg),
        )

    def get_overview(self) -> dict[str, Any]:
        sanitized = self.config_service.get_sanitized()
        ha = sanitized.get("home_assistant", {}) or {}
        chimes = sanitized.get("chimes", {}) or {}
        ui = self.db.get_ui_settings()
        presets = self.db.list_alexa_presets()
        history = self.db.list_history(category="alexa", limit=30)

        return {
            "device": {
                "device_id": ha.get("device_id", ""),
                "media_player_entity": ha.get("media_player_entity", ""),
                "announce_entity": ha.get("announce_entity", ""),
                "speak_entity": ha.get("speak_entity", ""),
                "volume_level": ha.get("volume_level"),
                "token_configured": bool(ha.get("token_configured")),
                "chime_sound": chimes.get("sound", "amzn_sfx_doorbell_chime_01"),
            },
            "settings": {
                "alexa_default_weather_location": ui.get("alexa_default_weather_location", ""),
                "alexa_default_chime_before": int(ui.get("alexa_default_chime_before", 0) or 0),
                "alexa_confirm_destructive": bool(ui.get("alexa_confirm_destructive", True)),
                "alexa_command_prefix": ui.get("alexa_command_prefix", ""),
            },
            "presets": presets,
            "history": history,
        }

    def send_text_command(
        self,
        command: str,
        *,
        dry_run: bool = False,
        device_id_override: str | None = None,
        chimes_before: int | None = None,
        sound: str | None = None,
        label: str | None = None,
        sleep_fn=None,
    ) -> dict[str, Any]:
        if sleep_fn is None:
            sleep_fn = time.sleep
        cleaned = str(command or "").strip()
        if not cleaned:
            raise ValueError("Command text cannot be empty.")

        cfg = self.config_service.load()
        ha_cfg = cfg.get("home_assistant", {}) or {}
        chimes_cfg = cfg.get("chimes", {}) or {}
        ui = self.db.get_ui_settings()

        prefix = str(ui.get("alexa_command_prefix", "") or "").strip()
        final_cmd = f"{prefix} {cleaned}".strip() if prefix and not cleaned.lower().startswith(prefix.lower()) else cleaned

        device_id = (
            str(device_id_override).strip()
            if device_id_override
            else str(ha_cfg.get("device_id", "")).strip()
        )
        if not device_id:
            raise RuntimeError(
                "`home_assistant.device_id` is not configured. Set it under Alexa Control Settings."
            )

        effective_chimes = (
            max(0, int(chimes_before))
            if chimes_before is not None
            else max(0, int(ui.get("alexa_default_chime_before", 0) or 0))
        )
        chosen_sound = (sound or "").strip() or str(
            chimes_cfg.get("sound", "amzn_sfx_doorbell_chime_01")
        )

        result = {
            "command": final_cmd,
            "device_id": device_id,
            "chimes_before": effective_chimes,
            "sound": chosen_sound,
            "dry_run": dry_run,
        }
        if dry_run:
            return result

        client = self._build_client(cfg)
        min_gap = max(0.5, float(chimes_cfg.get("min_call_gap_seconds", 1.5)))
        chime_dur = float(chimes_cfg.get("chime_duration_seconds", 3.5))

        lower_cmd = final_cmd.lower()
        is_spoken_cmd = any(
            kw in lower_cmd
            for kw in ("announce", "weather", "forecast", "news", "briefing", "remind")
        )
        pause_reason = f"Alexa: {label or final_cmd}"
        with self._pause_playback(pause_reason, sleep_fn=sleep_fn) as was_playing:
            if effective_chimes > 0:
                ha_mod.play_chimes(
                    client,
                    device_id,
                    chosen_sound,
                    count=effective_chimes,
                    duration_seconds=chime_dur,
                    min_gap_seconds=min_gap,
                    sleep_fn=sleep_fn,
                    wait_after_last=True,
                )

            client.send_text_command(device_id, final_cmd)
            if was_playing:
                tail = (
                    max(5.0, ha_mod.estimate_speech_seconds(final_cmd, chimes_cfg))
                    if is_spoken_cmd
                    else 2.5
                )
                sleep_fn(tail)
        self.db.add_history(
            "alexa",
            label or final_cmd,
            source=final_cmd,
            status="completed",
            details=f"device_id={device_id}",
        )
        return result

    def trigger_preset(
        self,
        preset_id: int,
        *,
        action: str = "run",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        preset = self.db.get_alexa_preset(preset_id)
        if preset is None:
            raise KeyError(f"Alexa preset {preset_id} not found.")
        if action == "off":
            cmd = preset.get("off_command_text", "").strip()
            if not cmd:
                raise ValueError(f"Preset '{preset['name']}' does not have an OFF command configured.")
            title = f"{preset['name']} (OFF)"
        elif action == "on":
            cmd = preset["command_text"]
            title = f"{preset['name']} (ON)"
        else:
            cmd = preset["command_text"]
            title = preset["name"]

        res = self.send_text_command(cmd, dry_run=dry_run, label=title)
        return {"preset": preset, "action": action, **res}

    def set_alarm_or_timer(
        self,
        *,
        kind: str,
        time_str: str | None = None,
        recurrence: str = "once",
        duration_minutes: int | None = None,
        duration_seconds: int | None = None,
        label: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        cmd = build_alarm_command(
            kind=kind,
            time_str=time_str,
            recurrence=recurrence,
            duration_minutes=duration_minutes,
            duration_seconds=duration_seconds,
            label=label,
        )
        return self.send_text_command(
            cmd,
            dry_run=dry_run,
            label=f"Set {kind}: {cmd}",
        )

    def announce_weather(
        self,
        *,
        mode: str = "current",
        location: str | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        ui = self.db.get_ui_settings()
        loc = (
            location.strip()
            if location is not None and location.strip()
            else str(ui.get("alexa_default_weather_location", "") or "").strip()
        )
        cmd = build_weather_command(mode, location=loc)
        return self.send_text_command(cmd, dry_run=dry_run, label=f"Weather ({mode})")

    def set_volume(self, volume_level: float, *, dry_run: bool = False) -> dict[str, Any]:
        clamped = round(max(0.0, min(1.0, float(volume_level))), 2)
        cfg = self.config_service.load()
        ha_cfg = cfg.get("home_assistant", {}) or {}
        entity = str(ha_cfg.get("media_player_entity", "")).strip()
        if not entity:
            raise RuntimeError(
                "`home_assistant.media_player_entity` is not configured in config.json."
            )
        result = {
            "media_player_entity": entity,
            "volume_level": clamped,
            "volume_percent": int(round(clamped * 100)),
            "dry_run": dry_run,
        }
        if dry_run:
            return result

        client = self._build_client(cfg)
        client.set_volume(entity, clamped)
        self.db.add_history(
            "alexa",
            f"Volume set to {result['volume_percent']}%",
            source=entity,
            status="completed",
        )
        return result

    def play_sound(
        self,
        *,
        sound: str | None = None,
        count: int = 1,
        dry_run: bool = False,
        sleep_fn=None,
    ) -> dict[str, Any]:
        if sleep_fn is None:
            sleep_fn = time.sleep
        cfg = self.config_service.load()
        ha_cfg = cfg.get("home_assistant", {}) or {}
        chimes_cfg = cfg.get("chimes", {}) or {}
        device_id = str(ha_cfg.get("device_id", "")).strip()
        if not device_id:
            raise RuntimeError("`home_assistant.device_id` is not configured.")
        chosen = (sound or "").strip() or str(
            chimes_cfg.get("sound", "amzn_sfx_doorbell_chime_01")
        )
        total = max(1, min(5, int(count)))
        result = {
            "device_id": device_id,
            "sound": chosen,
            "count": total,
            "dry_run": dry_run,
        }
        if dry_run:
            return result

        client = self._build_client(cfg)
        with self._pause_playback("Alexa sound", sleep_fn=sleep_fn) as was_playing:
            ha_mod.play_chimes(
                client,
                device_id,
                chosen,
                count=total,
                duration_seconds=float(chimes_cfg.get("chime_duration_seconds", 3.5)),
                min_gap_seconds=max(0.5, float(chimes_cfg.get("min_call_gap_seconds", 1.5))),
                sleep_fn=sleep_fn,
                wait_after_last=bool(was_playing),
            )
        self.db.add_history(
            "alexa",
            f"Sound: {chosen} (×{total})",
            source=chosen,
            status="completed",
        )
        return result

    def update_control_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        ha_keys = (
            "device_id",
            "media_player_entity",
            "announce_entity",
            "speak_entity",
            "volume_level",
            "clear_volume_level",
        )
        ha_patch = {
            k: updates[k] for k in ha_keys if k in updates and updates[k] is not None
        }
        if ha_patch and any(
            k != "clear_volume_level" or ha_patch.get("clear_volume_level")
            for k in ha_patch
        ):
            self.config_service.update_audio_and_global_config(home_assistant=ha_patch)

        if updates.get("chime_sound"):
            self.config_service.update_news_config(
                chimes={"sound": str(updates["chime_sound"]).strip()}
            )

        ui_keys = (
            "alexa_default_weather_location",
            "alexa_default_chime_before",
            "alexa_confirm_destructive",
            "alexa_command_prefix",
        )
        ui_patch = {
            k: updates[k] for k in ui_keys if k in updates and updates[k] is not None
        }
        if ui_patch:
            self.db.set_ui_settings(ui_patch)

        return self.get_overview()
