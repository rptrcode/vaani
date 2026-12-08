"""Background Scheduled Alarms & Reminders engine for Vaani WebUI.

Runs a lightweight daemon thread that checks SQLite ``scheduled_alarms`` against
IST (UTC+05:30) local time and executes due alarms/reminders in background worker
threads without blocking the FastAPI server or audio queue.

Each scheduled alarm/reminder can combine:
  1. Optional Echo volume adjustment (``media_player.volume_set``)
  2. Optional Alexa chimes before/after (``alexa_devices.send_sound``)
  3. Spoken notification message (``notify.send_message`` via speak or announce entity)
  4. Optional follow-up Alexa text command (e.g. ``turn on living room light``, ``what is the weather``)
  5. Optional background audio playback (cached MP3, local file, or YouTube URL via QueueWorker)
  6. Optional sync to a native Alexa Reminder (``remind me ...`` via send_text_command)
"""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from vaani.core import home_assistant as ha_mod
from vaani.core import rss_feeds as news_mod
from vaani.core import youtube as yt_mod
from vaani.db import Database
from vaani.services.alexa_service import AlexaService, format_alexa_time
from vaani.services.config_service import ConfigService
from vaani.services.queue_worker import QueueWorker

LOG = logging.getLogger(__name__)

TIME_HM_RE = re.compile(r"^(?P<h>\d{2}):(?P<m>\d{2})$")

# Built-in configurable examples (also mirrored in examples/alexa_alarms_example.json)
ALARM_EXAMPLES: list[dict[str, Any]] = [
    {
        "id": "morning_wakeup",
        "name": "Morning Wake-Up & Living Room Light ON",
        "time_hm": "07:00",
        "recurrence": "weekdays",
        "days_of_week": "",
        "enabled": True,
        "notification_message": "Good morning! It is {time}. Time to wake up and start the day!",
        "notify_mode": "speak",
        "chimes_before": 2,
        "chimes_after": 0,
        "chime_sound": "amzn_sfx_doorbell_chime_01",
        "volume_level": 0.6,
        "alexa_command": "turn on living room light",
        "audio_source": "",
    },
    {
        "id": "study_reminder",
        "name": "Evening Study Reminder",
        "time_hm": "17:30",
        "recurrence": "weekdays",
        "days_of_week": "",
        "enabled": True,
        "notification_message": "Hello! It is {time}. Time to put away screens and start studying!",
        "notify_mode": "announce",
        "chimes_before": 1,
        "chimes_after": 0,
        "chime_sound": "amzn_sfx_bell_short_chime_01",
        "volume_level": None,
        "alexa_command": "",
        "audio_source": "",
    },
    {
        "id": "bedtime_routine",
        "name": "Bedtime Reminder & Bedroom Lamp OFF",
        "time_hm": "21:00",
        "recurrence": "daily",
        "days_of_week": "",
        "enabled": True,
        "notification_message": "It is {time}. Time to brush your teeth and get ready for bed. Good night!",
        "notify_mode": "speak",
        "chimes_before": 1,
        "chimes_after": 1,
        "chime_sound": "amzn_sfx_bell_short_chime_02",
        "volume_level": 0.4,
        "alexa_command": "turn off bedroom lamp",
        "audio_source": "",
    },
    {
        "id": "weather_music_alarm",
        "name": "Morning Weather & Music Alarm",
        "time_hm": "06:30",
        "recurrence": "daily",
        "days_of_week": "",
        "enabled": True,
        "notification_message": "Rise and shine! It is {time}. Starting your morning update.",
        "notify_mode": "speak",
        "chimes_before": 1,
        "chimes_after": 0,
        "chime_sound": "",
        "volume_level": 0.5,
        "alexa_command": "what is the weather today",
        "audio_source": "",
    },
]


def validate_time_hm(time_hm: str) -> str:
    cleaned = str(time_hm or "").strip()
    match = TIME_HM_RE.match(cleaned)
    if not match:
        raise ValueError(f"Invalid time '{time_hm}'. Expected 24-hour HH:MM (e.g. '07:30').")
    h, m = int(match.group("h")), int(match.group("m"))
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"Invalid time '{time_hm}'. Hour must be 00-23 and minute 00-59.")
    return f"{h:02d}:{m:02d}"


def matches_weekday(recurrence: str, days_of_week: str, weekday: int) -> bool:
    """Return True if ``weekday`` (Mon=0..Sun=6) matches the recurrence rule."""
    if recurrence in {"once", "daily"}:
        return True
    if recurrence == "weekdays":
        return 0 <= weekday <= 4
    if recurrence == "weekends":
        return weekday in {5, 6}
    if recurrence == "custom":
        days = {
            int(tok.strip())
            for tok in str(days_of_week or "").split(",")
            if tok.strip().isdigit()
        }
        return weekday in days
    return True


def compute_next_fire_ist(
    alarm: dict[str, Any], now: datetime | None = None
) -> datetime | None:
    """Return the next IST datetime when ``alarm`` will fire, or None if disabled/invalid."""
    if not alarm.get("enabled"):
        return None
    try:
        hm = validate_time_hm(alarm["time_hm"])
    except ValueError:
        return None
    hour, minute = int(hm[:2]), int(hm[3:])
    dt_now = (now or datetime.now(ha_mod.IST_TZ)).astimezone(ha_mod.IST_TZ)

    for day_offset in range(0, 8):
        cand_date = dt_now + timedelta(days=day_offset)
        cand = cand_date.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if cand <= dt_now:
            continue
        if matches_weekday(
            str(alarm.get("recurrence", "daily")),
            str(alarm.get("days_of_week", "")),
            cand.weekday(),
        ):
            return cand
    return None


def render_alarm_message(alarm: dict[str, Any], now: datetime | None = None) -> str:
    """Render {time} and {name} templates inside an alarm notification message."""
    raw = str(alarm.get("notification_message", "") or "").strip()
    if not raw:
        return ""
    dt_now = (now or datetime.now(ha_mod.IST_TZ)).astimezone(ha_mod.IST_TZ)
    spoken_time = format_alexa_time(alarm.get("time_hm") or dt_now.strftime("%H:%M"))
    rendered = raw.replace("{time}", spoken_time).replace("{name}", str(alarm.get("name", "")))
    return news_mod.clean_text_for_tts(rendered)


def build_alexa_reminder_command(alarm: dict[str, Any]) -> str:
    """Build a native Alexa Reminder text command from a scheduled alarm row."""
    spoken_time = format_alexa_time(validate_time_hm(alarm["time_hm"]))
    rec = str(alarm.get("recurrence", "once"))
    msg = render_alarm_message(alarm) or str(alarm.get("name", "")).strip() or "alarm"
    if rec == "daily":
        return f"remind me every day at {spoken_time} to {msg}"
    if rec == "weekdays":
        return f"remind me every weekday at {spoken_time} to {msg}"
    if rec == "weekends":
        return f"remind me every weekend at {spoken_time} to {msg}"
    return f"remind me at {spoken_time} to {msg}"


class AlarmScheduler:
    """Background daemon scheduler executing configured alarms & notification reminders."""

    def __init__(
        self,
        db: Database,
        config_service: ConfigService,
        alexa_service: AlexaService,
        queue_worker: QueueWorker,
        *,
        poll_interval_seconds: float = 5.0,
        auto_start: bool = False,
    ) -> None:
        self.db = db
        self.config_service = config_service
        self.alexa_service = alexa_service
        self.queue_worker = queue_worker
        self.poll_interval_seconds = max(0.5, float(poll_interval_seconds))

        self._lock = threading.RLock()
        self._shutdown = threading.Event()
        self._thread: threading.Thread | None = None
        if auto_start:
            self.start_thread()

    def start_thread(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._shutdown.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="vaani-alarm-scheduler",
                daemon=True,
            )
            self._thread.start()

    def shutdown(self) -> None:
        self._shutdown.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def get_status(self, now: datetime | None = None) -> dict[str, Any]:
        dt_now = (now or datetime.now(ha_mod.IST_TZ)).astimezone(ha_mod.IST_TZ)
        ui = self.db.get_ui_settings()
        enabled = bool(ui.get("alarm_scheduler_enabled", True))
        alarms = self.db.list_scheduled_alarms()
        enabled_alarms = [a for a in alarms if a.get("enabled")]

        next_info: dict[str, Any] | None = None
        best_dt: datetime | None = None
        for alarm in enabled_alarms:
            cand = compute_next_fire_ist(alarm, now=dt_now)
            if cand is not None and (best_dt is None or cand < best_dt):
                best_dt = cand
                wait_mins = max(1, int(round((cand - dt_now).total_seconds() / 60)))
                next_info = {
                    "id": alarm["id"],
                    "name": alarm["name"],
                    "time_hm": alarm["time_hm"],
                    "next_run_ist": cand.strftime("%Y-%m-%d %I:%M %p IST"),
                    "in_minutes": wait_mins,
                }

        return {
            "running": self._thread is not None and self._thread.is_alive(),
            "enabled": enabled,
            "current_time_ist": dt_now.strftime("%Y-%m-%d %I:%M:%S %p IST"),
            "enabled_count": len(enabled_alarms),
            "total_count": len(alarms),
            "next_alarm": next_info,
        }

    def set_enabled(self, enabled: bool) -> dict[str, Any]:
        self.db.set_ui_settings({"alarm_scheduler_enabled": bool(enabled)})
        return self.get_status()

    def _run_loop(self) -> None:
        while not self._shutdown.is_set():
            try:
                self.tick_once()
            except Exception as exc:  # noqa: BLE001
                LOG.exception("Alarm scheduler tick error: %s", exc)
            self._shutdown.wait(timeout=self.poll_interval_seconds)

    def tick_once(
        self,
        *,
        now: datetime | None = None,
        background: bool = True,
    ) -> list[int]:
        """Check due alarms at ``now`` (IST) and trigger them. Returns triggered alarm IDs."""
        ui = self.db.get_ui_settings()
        if not bool(ui.get("alarm_scheduler_enabled", True)):
            return []

        dt_now = (now or datetime.now(ha_mod.IST_TZ)).astimezone(ha_mod.IST_TZ)
        cur_hm = dt_now.strftime("%H:%M")
        trigger_key = dt_now.strftime("%Y-%m-%d %H:%M")
        triggered_ids: list[int] = []

        for alarm in self.db.list_scheduled_alarms(enabled_only=True):
            if alarm.get("time_hm") != cur_hm:
                continue
            if alarm.get("last_triggered_key") == trigger_key:
                continue
            if not matches_weekday(
                str(alarm.get("recurrence", "daily")),
                str(alarm.get("days_of_week", "")),
                dt_now.weekday(),
            ):
                continue

            alarm_id = int(alarm["id"])
            # Stamp trigger key & auto-disable 'once' alarms BEFORE executing
            self.db.mark_alarm_triggered(
                alarm_id,
                trigger_key=trigger_key,
                status="running",
                disable_if_once=True,
            )
            triggered_ids.append(alarm_id)
            if background:
                threading.Thread(
                    target=self._execute_alarm_safe,
                    args=(alarm, dt_now),
                    name=f"echo-alarm-{alarm_id}",
                    daemon=True,
                ).start()
            else:
                self._execute_alarm_safe(alarm, dt_now)

        return triggered_ids

    def describe_alarm_plan(
        self, alarm: dict[str, Any], now: datetime | None = None
    ) -> dict[str, Any]:
        cfg = self.config_service.load()
        chimes_cfg = cfg.get("chimes", {}) or {}
        ha_cfg = cfg.get("home_assistant", {}) or {}

        rendered_msg = render_alarm_message(alarm, now=now)
        notify_mode = str(alarm.get("notify_mode", "speak") or "speak")
        sound = str(alarm.get("chime_sound", "") or "").strip() or str(
            chimes_cfg.get("sound", "amzn_sfx_doorbell_chime_01")
        )
        steps: list[str] = []
        if alarm.get("volume_level") is not None:
            steps.append(
                f"Set Echo volume to {int(round(float(alarm['volume_level']) * 100))}%"
            )
        if int(alarm.get("chimes_before", 0) or 0) > 0:
            steps.append(f"Play chime ×{alarm['chimes_before']} ({sound})")
        if notify_mode != "none" and rendered_msg:
            entity = (
                ha_cfg.get("announce_entity")
                if notify_mode == "announce"
                else ha_cfg.get("speak_entity")
            )
            steps.append(f"{notify_mode.upper()} ({entity or 'entity'}): {rendered_msg}")
        if int(alarm.get("chimes_after", 0) or 0) > 0:
            steps.append(f"Play chime ×{alarm['chimes_after']} ({sound})")
        if str(alarm.get("alexa_command", "") or "").strip():
            steps.append(f"Alexa text command: \"{alarm['alexa_command'].strip()}\"")
        if str(alarm.get("audio_source", "") or "").strip():
            steps.append(f"Play background audio: {alarm['audio_source'].strip()}")

        return {
            "alarm_id": alarm["id"],
            "name": alarm["name"],
            "time_hm": alarm["time_hm"],
            "rendered_message": rendered_msg,
            "alexa_reminder_command": build_alexa_reminder_command(alarm),
            "steps": steps,
        }

    def trigger_alarm(
        self,
        alarm_id: int,
        *,
        dry_run: bool = False,
        background: bool = True,
    ) -> dict[str, Any]:
        alarm = self.db.get_scheduled_alarm(alarm_id)
        if alarm is None:
            raise KeyError(f"Scheduled alarm {alarm_id} not found.")
        plan = self.describe_alarm_plan(alarm)
        if dry_run:
            return {"dry_run": True, "background": False, "plan": plan}

        if background:
            threading.Thread(
                target=self._execute_alarm_safe,
                args=(alarm, datetime.now(ha_mod.IST_TZ)),
                name=f"echo-alarm-manual-{alarm_id}",
                daemon=True,
            ).start()
            return {
                "dry_run": False,
                "background": True,
                "started": True,
                "plan": plan,
            }

        self._execute_alarm_safe(alarm, datetime.now(ha_mod.IST_TZ))
        return {"dry_run": False, "background": False, "started": True, "plan": plan}

    def sync_to_alexa_reminder(
        self, alarm_id: int, *, dry_run: bool = False
    ) -> dict[str, Any]:
        alarm = self.db.get_scheduled_alarm(alarm_id)
        if alarm is None:
            raise KeyError(f"Scheduled alarm {alarm_id} not found.")
        cmd = build_alexa_reminder_command(alarm)
        res = self.alexa_service.send_text_command(
            cmd,
            dry_run=dry_run,
            label=f"Sync Alexa Reminder: {alarm['name']}",
        )
        return {"alarm_id": alarm_id, "name": alarm["name"], **res}

    def _execute_alarm_safe(
        self, alarm: dict[str, Any], now: datetime, sleep_fn=None
    ) -> None:
        if sleep_fn is None:
            sleep_fn = ha_mod.time.sleep
        alarm_id = int(alarm["id"])
        try:
            cfg = self.config_service.load()
            ha_cfg = cfg.get("home_assistant", {}) or {}
            chimes_cfg = cfg.get("chimes", {}) or {}
            min_gap = max(0.5, float(chimes_cfg.get("min_call_gap_seconds", 1.5)))
            chime_dur = float(chimes_cfg.get("chime_duration_seconds", 3.5))
            device_id = str(ha_cfg.get("device_id", "")).strip()
            media_player = str(ha_cfg.get("media_player_entity", "")).strip()

            sound = str(alarm.get("chime_sound", "") or "").strip() or str(
                chimes_cfg.get("sound", "amzn_sfx_doorbell_chime_01")
            )
            before = max(0, int(alarm.get("chimes_before", 0) or 0))
            after = max(0, int(alarm.get("chimes_after", 0) or 0))
            notify_mode = str(alarm.get("notify_mode", "speak") or "speak")
            rendered_msg = render_alarm_message(alarm, now=now)
            alexa_cmd = str(alarm.get("alexa_command", "") or "").strip()
            audio_src = str(alarm.get("audio_source", "") or "").strip()

            needs_ha = bool(
                alarm.get("volume_level") is not None
                or before > 0
                or after > 0
                or (notify_mode != "none" and rendered_msg)
                or alexa_cmd
            )
            client: ha_mod.HomeAssistantClient | None = None
            if needs_ha:
                client = ha_mod.HomeAssistantClient(
                    base_url=str(ha_cfg.get("url", "http://localhost:8123")),
                    token=ha_mod.resolve_token(cfg),
                )

            with self.queue_worker.pause_for_announcement(
                f"reminder: {alarm.get('name', 'alarm')}",
                sleep_fn=sleep_fn,
            ) as was_playing:
                # 1. Optional volume
                if client and alarm.get("volume_level") is not None and media_player:
                    client.set_volume(media_player, float(alarm["volume_level"]))
                    sleep_fn(min_gap)

                # 2. Chimes before
                if client and before > 0 and device_id:
                    ha_mod.play_chimes(
                        client,
                        device_id,
                        sound,
                        count=before,
                        duration_seconds=chime_dur,
                        min_gap_seconds=min_gap,
                        sleep_fn=sleep_fn,
                        wait_after_last=bool(
                            rendered_msg or alexa_cmd or after > 0 or was_playing
                        ),
                    )

                # 3. Spoken notification (speak or announce)
                if client and notify_mode != "none" and rendered_msg:
                    entity = (
                        str(ha_cfg.get("announce_entity", "")).strip()
                        if notify_mode == "announce"
                        else str(ha_cfg.get("speak_entity", "")).strip()
                    )
                    if entity:
                        client.send_notify(entity, rendered_msg)
                        if after > 0 or alexa_cmd or audio_src or was_playing:
                            sleep_fn(
                                ha_mod.estimate_speech_seconds(rendered_msg, chimes_cfg)
                            )

                # 4. Chimes after
                if client and after > 0 and device_id:
                    ha_mod.play_chimes(
                        client,
                        device_id,
                        sound,
                        count=after,
                        duration_seconds=chime_dur,
                        min_gap_seconds=min_gap,
                        sleep_fn=sleep_fn,
                        wait_after_last=bool(alexa_cmd or audio_src or was_playing),
                    )

                # 5. Follow-up Alexa text command
                if client and alexa_cmd and device_id:
                    client.send_text_command(device_id, alexa_cmd)
                    if audio_src or was_playing:
                        sleep_fn(min_gap)

            # 6. Optional background audio via QueueWorker
            if audio_src:
                is_url = yt_mod.is_url(audio_src)
                if is_url:
                    item = {
                        "source_type": "youtube",
                        "source": audio_src,
                        "title": f"{alarm['name']} (Alarm Audio)",
                        "keep_cache": True,
                    }
                else:
                    p = Path(audio_src).expanduser().resolve()
                    item = {
                        "source_type": "local",
                        "source": str(p),
                        "local_path": str(p),
                        "title": p.stem,
                        "keep_cache": True,
                    }
                self.queue_worker.play_now([item], replace_queue=False)

            self.db.mark_alarm_triggered(alarm_id, status="completed")
            self.db.add_history(
                "alexa",
                f"Alarm: {alarm['name']}",
                source=rendered_msg or alexa_cmd or audio_src or alarm["time_hm"],
                status="completed",
                details=f"Scheduled {alarm['time_hm']} ({alarm['recurrence']})",
            )
        except Exception as exc:  # noqa: BLE001
            LOG.exception("Scheduled alarm %s (%s) failed: %s", alarm_id, alarm.get("name"), exc)
            self.db.mark_alarm_triggered(alarm_id, status=f"failed: {str(exc)[:180]}")
            self.db.add_history(
                "alexa",
                f"Alarm: {alarm.get('name', alarm_id)}",
                source=alarm.get("time_hm", ""),
                status="failed",
                details=str(exc)[:300],
            )
