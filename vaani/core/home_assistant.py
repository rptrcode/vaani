"""Home Assistant REST client, IST scheduling helpers, news playback, and audio orchestration."""

from __future__ import annotations

import json
import logging
import os
import random
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from vaani import REPO_ROOT
from vaani.core import audio_backend as audio_mod
from vaani.core import rss_feeds as news_mod
from vaani.core import youtube as yt_mod

LOG = logging.getLogger(__name__)
IST_TZ = timezone(timedelta(hours=5, minutes=30), "IST")


def data_paths(data_dir: Path) -> dict[str, Path]:
    """Return standardized paths under ``data/`` (backward-compatible with existing data files)."""
    return {
        "cache": data_dir / "echo-player-cache.json",
        "state": data_dir / "echo-player-state.json",
        "db": data_dir / "webui.db",
        "log": data_dir / "vaani.log",
        "legacy_player_log": data_dir / "echo-player.log",
        "legacy_audio_log": data_dir / "echo-audio.log",
        "uploads": data_dir / "uploads",
    }


def format_size_mb(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "0 MB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def format_ist_timestamp(raw_iso: str | None) -> str:
    """Format an ISO-8601 timestamp into readable IST (UTC+05:30)."""
    if not raw_iso:
        return "never"
    try:
        dt = datetime.fromisoformat(str(raw_iso))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt_ist = dt.astimezone(IST_TZ)
        return dt_ist.strftime("%Y-%m-%d %I:%M:%S %p IST")
    except ValueError:
        return str(raw_iso)


def format_spoken_time_ist(now: datetime | None = None) -> str:
    """Format current IST time naturally for Alexa speech (e.g. 'The time is 9:15 AM.')."""
    dt = now or datetime.now(IST_TZ)
    dt = dt.replace(tzinfo=IST_TZ) if dt.tzinfo is None else dt.astimezone(IST_TZ)
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    if dt.minute == 0:
        return f"The time is {hour} {ampm}."
    return f"The time is {hour}:{dt.minute:02d} {ampm}."


def _parse_hhmm_minutes(raw: str, default_minutes: int) -> int:
    """Parse 'HH:MM' or 'HH:MM:SS' into minutes since midnight (0..1440)."""
    text = str(raw or "").strip()
    parts = text.split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1]) if len(parts) > 1 else 0
        if hour == 24 and minute == 0:
            return 1440
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour * 60 + minute
    except (ValueError, IndexError):
        pass
    return default_minutes


def _minute_in_window(minute_of_day: int, start_min: int, end_min: int) -> bool:
    """Check whether minute_of_day falls in half-open window [start_min, end_min)."""
    if start_min == end_min:
        return True
    if start_min < end_min:
        return start_min <= minute_of_day < end_min
    return minute_of_day >= start_min or minute_of_day < end_min


def _get_active_schedules(schedule_cfg: dict[str, Any]) -> list[dict[str, Any]]:
    raw = schedule_cfg.get("active_schedules")
    if not isinstance(raw, list) or not raw:
        raw = schedule_cfg.get("windows")
    if not isinstance(raw, list):
        return []
    return [w for w in raw if isinstance(w, dict)]


def _find_matching_window(
    schedule_cfg: dict[str, Any],
    dt: datetime,
) -> dict[str, Any] | None:
    windows = _get_active_schedules(schedule_cfg)
    if not windows:
        return None
    mod = dt.hour * 60 + dt.minute
    for win in windows:
        start_m = _parse_hhmm_minutes(win.get("start", "00:00"), 0)
        end_m = _parse_hhmm_minutes(win.get("end", "24:00"), 1440)
        if _minute_in_window(mod, start_m, end_m):
            return win
    return None


def seconds_until_next_run(
    schedule_cfg: dict[str, Any],
    now: datetime | None = None,
) -> float:
    """Calculate seconds until the next scheduled news playback."""
    now_local = now or datetime.now(IST_TZ)
    windows = _get_active_schedules(schedule_cfg)
    if windows:
        base_hour = now_local.replace(minute=0, second=0, microsecond=0)
        for hour_offset in range(0, 49):
            hour_dt = base_hour + timedelta(hours=hour_offset)
            candidates: list[datetime] = []
            for win in windows:
                win_mins = win.get("at_minutes")
                if not isinstance(win_mins, list) or not win_mins:
                    continue
                start_m = _parse_hhmm_minutes(win.get("start", "00:00"), 0)
                end_m = _parse_hhmm_minutes(win.get("end", "24:00"), 1440)
                for m in sorted({max(0, min(59, int(x))) for x in win_mins}):
                    cand = hour_dt.replace(minute=m)
                    if cand <= now_local:
                        continue
                    if _minute_in_window(cand.hour * 60 + cand.minute, start_m, end_m):
                        candidates.append(cand)
            if candidates:
                next_run = min(candidates)
                return max(1.0, (next_run - now_local).total_seconds())

    at_minutes = schedule_cfg.get("at_minutes")
    if isinstance(at_minutes, list) and at_minutes:
        valid_mins = sorted({max(0, min(59, int(m))) for m in at_minutes})
        candidates = []
        for target_min in valid_mins:
            cand = now_local.replace(minute=target_min, second=0, microsecond=0)
            if cand <= now_local:
                cand += timedelta(hours=1)
            candidates.append(cand)
        next_run = min(candidates)
        return max(1.0, (next_run - now_local).total_seconds())

    interval_min = max(1, int(schedule_cfg.get("interval_minutes", 60)))
    align_minute = schedule_cfg.get("align_to_minute")
    if interval_min == 60 and align_minute is not None:
        target_min = max(0, min(59, int(align_minute)))
        candidate = now_local.replace(minute=target_min, second=0, microsecond=0)
        if candidate <= now_local:
            candidate += timedelta(hours=1)
        return max(1.0, (candidate - now_local).total_seconds())

    return float(interval_min * 60)


def format_next_update_ist(
    schedule_cfg: dict[str, Any],
    now: datetime | None = None,
) -> str:
    """Format the next scheduled update time in IST (e.g. 'Next update will be at 10:45 AM.')."""
    dt_now = now or datetime.now(IST_TZ)
    dt_now = dt_now.replace(tzinfo=IST_TZ) if dt_now.tzinfo is None else dt_now.astimezone(IST_TZ)
    wait_secs = seconds_until_next_run(schedule_cfg, now=dt_now)
    next_dt = dt_now + timedelta(seconds=wait_secs)
    hour = next_dt.hour % 12 or 12
    ampm = "AM" if next_dt.hour < 12 else "PM"
    if next_dt.minute == 0:
        return f"Next update will be at {hour} {ampm}."
    return f"Next update will be at {hour}:{next_dt.minute:02d} {ampm}."


def is_within_allowed_hours(
    schedule_cfg: dict[str, Any],
    now: datetime | None = None,
) -> bool:
    """Return True if current local time is allowed by active_schedules and quiet_hours."""
    now_local = now or datetime.now(IST_TZ)
    if _get_active_schedules(schedule_cfg):
        if _find_matching_window(schedule_cfg, now_local) is None:
            return False

    qh = schedule_cfg.get("quiet_hours", {})
    if not isinstance(qh, dict) or not qh.get("enabled"):
        return True
    current_hms = now_local.strftime("%H:%M:%S")
    after = str(qh.get("after", "08:00:00"))
    before = str(qh.get("before", "21:00:00"))
    if after <= before:
        return after <= current_hms <= before
    return current_hms >= after or current_hms <= before


def format_interval_label(interval_minutes: int) -> str:
    mins = max(1, int(interval_minutes))
    if mins == 60:
        return "hourly"
    if mins % 60 == 0:
        return f"{mins // 60}-hour"
    return f"{mins}-minute"


def render_schedule_template(
    text: str,
    schedule_cfg: dict[str, Any],
    now: datetime | None = None,
) -> str:
    if not text or ("{" not in text):
        return text
    mins = max(1, int(schedule_cfg.get("interval_minutes", 60)))
    active_win = _find_matching_window(schedule_cfg, now or datetime.now(IST_TZ))
    if active_win:
        win_mins = active_win.get("at_minutes")
        if isinstance(win_mins, list) and win_mins:
            unique_count = len({max(0, min(59, int(x))) for x in win_mins})
            mins = max(1, round(60 / unique_count))
    return (
        text.replace("{interval}", format_interval_label(mins))
        .replace("{interval_minutes}", str(mins))
    )


def select_from_text_pool(
    value: Any,
    pool_key: str,
    mode: str,
    state: dict[str, Any],
    schedule_cfg: dict[str, Any],
    default: str = "",
) -> str:
    """Pick the next text from a list pool (or single string) and render placeholders."""
    if isinstance(value, list):
        candidates = [
            render_schedule_template(str(item).strip(), schedule_cfg)
            for item in value
            if str(item).strip()
        ]
    elif isinstance(value, str) and value.strip():
        candidates = [render_schedule_template(value.strip(), schedule_cfg)]
    else:
        candidates = (
            [render_schedule_template(default.strip(), schedule_cfg)]
            if default.strip()
            else []
        )

    if not candidates:
        return ""
    if len(candidates) == 1:
        return candidates[0]

    idx_key = f"{pool_key}_index"
    last_key = f"{pool_key}_last"
    mode_norm = (mode or "rotate").strip().lower()
    if mode_norm == "random":
        last = str(state.get(last_key, ""))
        choices = [c for c in candidates if c != last] or candidates
        chosen = random.choice(choices)
        state[last_key] = chosen
        return chosen

    idx = int(state.get(idx_key, 0)) % len(candidates)
    chosen = candidates[idx]
    state[idx_key] = (idx + 1) % len(candidates)
    state[last_key] = chosen
    return chosen


SPEECH_RATE_PRESETS: dict[str, float] = {
    "x-slow": 0.6,
    "slow": 0.75,
    "medium": 1.0,
    "fast": 1.2,
    "x-fast": 1.4,
}


def normalize_speech_rate(raw: Any) -> str:
    """Normalize speech_rate config (e.g. 85, '85%', 'slow', 'medium') for Alexa SSML."""
    if raw is None:
        return "100%"
    if isinstance(raw, (int, float)):
        pct = max(20, min(200, int(round(raw))))
        return f"{pct}%"
    text = str(raw).strip().lower()
    if not text:
        return "100%"
    if text in SPEECH_RATE_PRESETS:
        return text
    digits = text[:-1] if text.endswith("%") else text
    try:
        pct = max(20, min(200, int(round(float(digits)))))
        return f"{pct}%"
    except ValueError:
        return "100%"


def speech_rate_multiplier(raw: Any) -> float:
    """Return relative speaking speed multiplier (e.g. '85%' -> 0.85)."""
    norm = normalize_speech_rate(raw)
    if norm in SPEECH_RATE_PRESETS:
        return SPEECH_RATE_PRESETS[norm]
    if norm.endswith("%"):
        try:
            return max(0.2, min(2.0, float(norm[:-1]) / 100.0))
        except ValueError:
            pass
    return 1.0


def wrap_ssml_speech_rate(text: str, speech_rate: Any) -> str:
    """Wrap plain text in Alexa SSML <prosody rate='...'> when speech_rate != normal."""
    if not text:
        return text
    norm = normalize_speech_rate(speech_rate)
    if norm in ("100%", "medium") or "<speak>" in text:
        return text
    escaped = (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f'<speak><prosody rate="{norm}">{escaped}</prosody></speak>'


def estimate_speech_seconds(text: str, chimes_cfg: dict[str, Any]) -> float:
    """Estimate how long Alexa takes to speak ``text`` before the next chime/action."""
    words = len(text.split())
    min_gap = max(0.5, float(chimes_cfg.get("min_call_gap_seconds", 1.5)))
    if words == 0:
        return min_gap
    base_wps = max(0.5, float(chimes_cfg.get("speech_words_per_second", 2.2)))
    rate_mult = speech_rate_multiplier(chimes_cfg.get("speech_rate"))
    effective_wps = max(0.3, base_wps * rate_mult)
    buffer_sec = max(0.0, float(chimes_cfg.get("speech_buffer_seconds", 3.0)))
    return max(min_gap, round(words / effective_wps + buffer_sec, 1))


class HomeAssistantClient:
    """Minimal REST API client for Home Assistant notify, media_player & alexa_devices."""

    def __init__(self, base_url: str, token: str, timeout: int = 15) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token.strip()
        self.timeout = timeout

    def call_service(
        self,
        domain: str,
        service: str,
        payload: dict[str, Any],
    ) -> dict[str, Any] | list[Any]:
        if not self.token:
            raise RuntimeError(
                "Home Assistant token is missing. Configure it under Local Files & Settings → Home Assistant."
            )
        url = f"{self.base_url}/api/services/{domain}/{service}"
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}

    def send_notify(
        self,
        entity_id: str,
        message: str,
        speech_rate: Any = None,
    ) -> None:
        payload_msg = (
            wrap_ssml_speech_rate(message, speech_rate)
            if speech_rate is not None and not entity_id.endswith("_announce")
            else message
        )
        self.call_service(
            "notify",
            "send_message",
            {"entity_id": entity_id, "message": payload_msg},
        )

    def set_volume(self, media_player_entity: str, volume_level: float) -> None:
        self.call_service(
            "media_player",
            "volume_set",
            {"entity_id": media_player_entity, "volume_level": float(volume_level)},
        )

    def send_sound(self, device_id: str, sound: str) -> None:
        self.call_service(
            "alexa_devices",
            "send_sound",
            {"device_id": device_id, "sound": sound},
        )

    def send_text_command(self, device_id: str, command: str) -> None:
        self.call_service(
            "alexa_devices",
            "send_text_command",
            {"device_id": device_id, "text_command": command},
        )


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")
    return json.loads(config_path.read_text(encoding="utf-8"))


def resolve_token(cfg: dict[str, Any]) -> str:
    ha = cfg.get("home_assistant", {})
    env_name = str(ha.get("token_env", "HA_TOKEN") or "HA_TOKEN")
    return os.environ.get(env_name, "").strip() or str(ha.get("token", "")).strip()


def load_json_file(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def save_json_file(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def play_chimes(
    client: HomeAssistantClient,
    device_id: str,
    sound: str,
    count: int,
    duration_seconds: float,
    min_gap_seconds: float = 1.5,
    sleep_fn=None,
    wait_after_last: bool = True,
) -> None:
    """Play ``count`` Alexa chimes via ``alexa_devices.send_sound`` with safe pacing."""
    if sleep_fn is None:
        sleep_fn = time.sleep
    total = max(0, int(count))
    pause = max(float(min_gap_seconds), float(duration_seconds))
    for i in range(total):
        client.send_sound(device_id, sound)
        is_last = i == total - 1
        if not is_last or wait_after_last:
            sleep_fn(pause)


def is_cache_stale(cache_data: dict[str, Any], refresh_hours: float) -> bool:
    stories = cache_data.get("stories")
    fetched_at_raw = cache_data.get("fetched_at")
    if not stories or not fetched_at_raw:
        return True
    try:
        fetched_at = datetime.fromisoformat(str(fetched_at_raw))
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=timezone.utc)
        age = datetime.now(timezone.utc) - fetched_at
        return age >= timedelta(hours=refresh_hours)
    except ValueError:
        return True


def fetch_and_cache_news(cfg: dict[str, Any], data_dir: Path) -> dict[str, Any]:
    """Fetch stories from all configured RSS feeds and store them in the local cache."""
    news_cfg = cfg.get("news", {})
    feeds = [str(f).strip() for f in news_cfg.get("feeds", []) if str(f).strip()]
    timeout = int(news_cfg.get("timeout_seconds", 10))
    max_cached = int(news_cfg.get("max_cached_stories", 50))

    items: list[news_mod.NewsItem] = []
    errors: list[str] = []
    seen_titles: set[str] = set()

    for feed_url in feeds:
        try:
            fetched = news_mod.fetch_feed(feed_url, timeout=timeout)
            for item in fetched:
                key = item.title.lower()
                if key in seen_titles:
                    continue
                seen_titles.add(key)
                items.append(item)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{feed_url}: {exc}")

    shuffle_stories = bool(news_cfg.get("shuffle_stories", False))
    if shuffle_stories and len(items) > 1:
        random.shuffle(items)

    items = items[: max(1, max_cached)]
    now_iso = datetime.now(timezone.utc).isoformat()
    cache_payload = {
        "fetched_at": now_iso,
        "count": len(items),
        "shuffled": shuffle_stories,
        "errors": errors,
        "stories": [
            {
                "title": it.title,
                "summary": it.summary,
                "link": it.link,
                "source": it.source,
            }
            for it in items
        ],
    }

    paths = data_paths(data_dir)
    if items:
        save_json_file(paths["cache"], cache_payload)
        state = load_json_file(paths["state"], {})
        state["story_cursor"] = 0
        save_json_file(paths["state"], state)

    return cache_payload


def prepare_next_batch(
    cfg: dict[str, Any],
    data_dir: Path,
    skip_announcement: bool = False,
) -> dict[str, Any]:
    """Pull the next custom announcement + next N cached stories and advance cursors."""
    paths = data_paths(data_dir)
    news_cfg = cfg.get("news", {})
    ann_cfg = cfg.get("announcements", {})
    chimes_cfg = cfg.get("chimes", {})

    refresh_hours = float(news_cfg.get("cache_refresh_hours", 24))
    cache_data = load_json_file(paths["cache"], {})
    if is_cache_stale(cache_data, refresh_hours):
        fresh = fetch_and_cache_news(cfg, data_dir)
        if fresh.get("stories"):
            cache_data = fresh

    raw_stories = cache_data.get("stories", [])
    state = load_json_file(
        paths["state"],
        {"story_cursor": 0, "announcement_index": 0, "last_announcement": ""},
    )

    announcement = ""
    delay_seconds = 0
    schedule_cfg = cfg.get("schedule", {})
    if not skip_announcement:
        rendered_pool = [
            render_schedule_template(str(m), schedule_cfg)
            for m in ann_cfg.get("pool", [])
        ]
        announcement, delay_seconds = news_mod.select_announcement(
            pool=rendered_pool,
            mode=str(ann_cfg.get("selection_mode", "rotate")),
            state=state,
        )

    stories_per_play = max(1, int(news_cfg.get("stories_per_play", 3)))
    shuffle_stories = bool(news_cfg.get("shuffle_stories", False))
    selected_items: list[news_mod.NewsItem] = []
    if raw_stories:
        if shuffle_stories and not cache_data.get("shuffled") and len(raw_stories) > 1:
            random.shuffle(raw_stories)
            cache_data["stories"] = raw_stories
            cache_data["shuffled"] = True
            save_json_file(paths["cache"], cache_data)
            state["story_cursor"] = 0

        cursor = int(state.get("story_cursor", 0)) % len(raw_stories)
        count = min(stories_per_play, len(raw_stories))
        for offset in range(count):
            entry = raw_stories[(cursor + offset) % len(raw_stories)]
            selected_items.append(
                news_mod.NewsItem(
                    title=str(entry.get("title", "")),
                    summary=str(entry.get("summary", "")),
                    link=str(entry.get("link", "")),
                    source=str(entry.get("source", "")),
                )
            )
        next_cursor = cursor + count
        if next_cursor >= len(raw_stories):
            if shuffle_stories and len(raw_stories) > 1:
                random.shuffle(raw_stories)
                cache_data["stories"] = raw_stories
                cache_data["shuffled"] = True
                save_json_file(paths["cache"], cache_data)
                state["story_cursor"] = 0
            else:
                state["story_cursor"] = next_cursor % len(raw_stories)
        else:
            state["story_cursor"] = next_cursor

    text_mode = str(
        news_cfg.get("text_selection_mode")
        or ann_cfg.get("selection_mode")
        or "rotate"
    )
    intro_text = select_from_text_pool(
        news_cfg.get("intro_text", news_mod.INTRO_TEXT),
        pool_key="intro_text",
        mode=text_mode,
        state=state,
        schedule_cfg=schedule_cfg,
        default=news_mod.INTRO_TEXT,
    )
    outro_text = select_from_text_pool(
        news_cfg.get("outro_text", news_mod.OUTRO_TEXT),
        pool_key="outro_text",
        mode=text_mode,
        state=state,
        schedule_cfg=schedule_cfg,
        default=news_mod.OUTRO_TEXT,
    )
    if ann_cfg.get("announce_next_update", False):
        next_update_text = format_next_update_ist(schedule_cfg)
        outro_text = " ".join(part for part in (outro_text, next_update_text) if part).strip()
    time_text = format_spoken_time_ist() if ann_cfg.get("announce_time", False) else ""
    max_chars = int(news_cfg.get("max_chars", 1400))
    pause_between_stories = max(
        0.0, float(news_cfg.get("pause_between_stories_seconds", 0.0))
    )

    combined_intro = " ".join(
        part for part in (announcement, time_text, intro_text) if part
    ).strip()
    plain_intro = " ".join(part for part in (time_text, intro_text) if part).strip()
    story_segments = news_mod.format_story_segments(
        selected_items, max_chars=max_chars, intro=combined_intro, outro=""
    )
    plain_story_segments = news_mod.format_story_segments(
        selected_items, max_chars=max_chars, intro=plain_intro, outro=outro_text
    )
    body_message = news_mod.format_briefing(
        selected_items, max_chars=max_chars, intro=combined_intro, outro=""
    )
    full_message = news_mod.format_briefing(
        selected_items, max_chars=max_chars, intro=plain_intro, outro=outro_text
    )

    state["last_played_at"] = datetime.now(timezone.utc).isoformat()
    save_json_file(paths["state"], state)

    remaining = max(0, len(raw_stories) - int(state.get("story_cursor", 0)))
    return {
        "announcement": announcement,
        "announcement_delay_seconds": delay_seconds,
        "story_segments": story_segments,
        "plain_story_segments": plain_story_segments,
        "pause_between_stories_seconds": pause_between_stories,
        "body_message": body_message,
        "outro_message": outro_text if selected_items else "",
        "message": full_message,
        "chimes": {
            "enabled": bool(chimes_cfg.get("enabled", False)),
            "sound": str(chimes_cfg.get("sound", "amzn_sfx_doorbell_chime_01")),
            "chime_duration_seconds": float(chimes_cfg.get("chime_duration_seconds", 3)),
            "before_intro": max(0, int(chimes_cfg.get("before_intro", 1))),
            "before_outro": max(0, int(chimes_cfg.get("before_outro", 1))),
            "after_outro": max(0, int(chimes_cfg.get("after_outro", 2))),
        },
        "titles": [s.title for s in selected_items],
        "cached_total": len(raw_stories),
        "remaining_in_cycle": remaining,
    }


def play_once(
    config_path: Path,
    data_dir: Path,
    dry_run: bool = False,
    skip_announcement: bool = False,
    chime_overrides: dict[str, Any] | None = None,
    sleep_fn=None,
    wait_for_completion: bool = False,
) -> dict[str, Any]:
    """Play configurable chimes, intro/announcement, cached stories, and outro."""
    if sleep_fn is None:
        sleep_fn = time.sleep
    cfg = load_config(config_path)
    if chime_overrides:
        chimes_cfg = dict(cfg.get("chimes", {}))
        chimes_cfg.update(chime_overrides)
        cfg["chimes"] = chimes_cfg
    batch = prepare_next_batch(
        cfg, data_dir=data_dir, skip_announcement=skip_announcement
    )
    if dry_run:
        return batch

    ha_cfg = cfg.get("home_assistant", {})
    chimes_cfg = cfg.get("chimes", {})
    client = HomeAssistantClient(
        base_url=str(ha_cfg.get("url", "http://localhost:8123")),
        token=resolve_token(cfg),
    )

    min_gap = max(0.5, float(chimes_cfg.get("min_call_gap_seconds", 1.5)))
    volume = ha_cfg.get("volume_level")
    media_player = str(ha_cfg.get("media_player_entity", "")).strip()
    if volume is not None and media_player:
        client.set_volume(media_player, float(volume))
        sleep_fn(min_gap)

    device_id = str(ha_cfg.get("device_id", "")).strip()
    announce_entity = str(ha_cfg.get("announce_entity", "")).strip()
    speak_entity = str(ha_cfg.get("speak_entity", "")).strip()
    speech_rate = chimes_cfg.get("speech_rate")
    chime_info = batch["chimes"]
    use_chimes = chime_info["enabled"] and bool(device_id)

    if use_chimes:
        sound = chime_info["sound"]
        chime_dur = chime_info["chime_duration_seconds"]
        before_intro = chime_info["before_intro"]
        before_outro = chime_info["before_outro"]
        after_outro = chime_info["after_outro"]
        outro_msg = batch["outro_message"]

        if before_intro > 0:
            play_chimes(
                client, device_id, sound, count=before_intro,
                duration_seconds=chime_dur, min_gap_seconds=min_gap,
                sleep_fn=sleep_fn, wait_after_last=True,
            )

        story_pause = batch["pause_between_stories_seconds"]
        segments = batch["story_segments"]
        has_after_stories = before_outro > 0 or bool(outro_msg) or after_outro > 0
        if speak_entity and segments:
            if story_pause > 0 and len(segments) > 1:
                for idx, segment in enumerate(segments):
                    client.send_notify(speak_entity, segment, speech_rate=speech_rate)
                    is_last = idx == len(segments) - 1
                    if not is_last:
                        sleep_fn(estimate_speech_seconds(segment, chimes_cfg) + story_pause)
                    elif has_after_stories or wait_for_completion:
                        sleep_fn(estimate_speech_seconds(segment, chimes_cfg))
            elif batch["body_message"]:
                client.send_notify(speak_entity, batch["body_message"], speech_rate=speech_rate)
                if has_after_stories or wait_for_completion:
                    sleep_fn(estimate_speech_seconds(batch["body_message"], chimes_cfg))

        if before_outro > 0:
            play_chimes(
                client, device_id, sound, count=before_outro,
                duration_seconds=chime_dur, min_gap_seconds=min_gap,
                sleep_fn=sleep_fn,
                wait_after_last=bool(outro_msg or after_outro > 0 or wait_for_completion),
            )

        if speak_entity and outro_msg:
            client.send_notify(speak_entity, outro_msg, speech_rate=speech_rate)
            if after_outro > 0 or wait_for_completion:
                sleep_fn(estimate_speech_seconds(outro_msg, chimes_cfg))

        if after_outro > 0:
            play_chimes(
                client, device_id, sound, count=after_outro,
                duration_seconds=chime_dur, min_gap_seconds=min_gap,
                sleep_fn=sleep_fn, wait_after_last=bool(wait_for_completion),
            )
    else:
        if batch["announcement"] and announce_entity:
            client.send_notify(announce_entity, batch["announcement"])
            sleep_fn(batch["announcement_delay_seconds"])

        story_pause = batch["pause_between_stories_seconds"]
        plain_segments = batch["plain_story_segments"]
        if speak_entity:
            if story_pause > 0 and len(plain_segments) > 1:
                for idx, segment in enumerate(plain_segments):
                    client.send_notify(speak_entity, segment, speech_rate=speech_rate)
                    is_last = idx == len(plain_segments) - 1
                    if not is_last:
                        sleep_fn(estimate_speech_seconds(segment, chimes_cfg) + story_pause)
                    elif batch["outro_message"] or wait_for_completion:
                        sleep_fn(estimate_speech_seconds(segment, chimes_cfg))
                if batch["outro_message"]:
                    client.send_notify(speak_entity, batch["outro_message"], speech_rate=speech_rate)
                    if wait_for_completion:
                        sleep_fn(estimate_speech_seconds(batch["outro_message"], chimes_cfg))
            else:
                client.send_notify(speak_entity, batch["message"], speech_rate=speech_rate)
                if wait_for_completion:
                    sleep_fn(estimate_speech_seconds(batch["message"], chimes_cfg))

    return batch


def speak_custom_text(
    config_path: Path,
    text: str,
    dry_run: bool = False,
    chimes_before: int = 0,
    chimes_after: int = 0,
    sound: str | None = None,
    sleep_fn=None,
    wait_for_completion: bool = False,
) -> dict[str, Any]:
    """Speak custom text directly on Echo Dot with optional chimes."""
    if sleep_fn is None:
        sleep_fn = time.sleep
    cfg = load_config(config_path)
    cleaned = news_mod.clean_text_for_tts(text)
    if not cleaned:
        raise RuntimeError("Custom text is empty after cleaning.")

    ha_cfg = cfg.get("home_assistant", {})
    chimes_cfg = cfg.get("chimes", {})
    chosen_sound = sound or str(chimes_cfg.get("sound", "amzn_sfx_doorbell_chime_01"))
    before_count = max(0, int(chimes_before))
    after_count = max(0, int(chimes_after))

    result = {
        "text": cleaned,
        "sound": chosen_sound,
        "chimes_before": before_count,
        "chimes_after": after_count,
    }
    if dry_run:
        return result

    min_gap = max(0.5, float(chimes_cfg.get("min_call_gap_seconds", 1.5)))
    chime_dur = float(chimes_cfg.get("chime_duration_seconds", 3.5))
    device_id = str(ha_cfg.get("device_id", "")).strip()

    client = HomeAssistantClient(
        base_url=str(ha_cfg.get("url", "http://localhost:8123")),
        token=resolve_token(cfg),
    )

    volume = ha_cfg.get("volume_level")
    media_player = str(ha_cfg.get("media_player_entity", "")).strip()
    if volume is not None and media_player:
        client.set_volume(media_player, float(volume))
        sleep_fn(min_gap)

    speak_entity = str(ha_cfg.get("speak_entity", "")).strip()
    if not speak_entity:
        raise RuntimeError("`home_assistant.speak_entity` is not configured in config.json.")

    if before_count > 0 and device_id:
        play_chimes(
            client, device_id, chosen_sound, count=before_count,
            duration_seconds=chime_dur, min_gap_seconds=min_gap,
            sleep_fn=sleep_fn, wait_after_last=True,
        )

    client.send_notify(speak_entity, cleaned, speech_rate=chimes_cfg.get("speech_rate"))

    if after_count > 0 and device_id:
        sleep_fn(estimate_speech_seconds(cleaned, chimes_cfg))
        play_chimes(
            client, device_id, chosen_sound, count=after_count,
            duration_seconds=chime_dur, min_gap_seconds=min_gap,
            sleep_fn=sleep_fn, wait_after_last=bool(wait_for_completion),
        )
    elif wait_for_completion:
        sleep_fn(estimate_speech_seconds(cleaned, chimes_cfg))

    return result


def _build_audio_ha_client(
    cfg: dict[str, Any],
    backend: audio_mod.AudioBackend,
    *,
    volume_level: float | None,
    before_count: int,
    after_count: int,
) -> tuple[HomeAssistantClient | None, str, str]:
    ha_cfg = cfg.get("home_assistant", {})
    token = resolve_token(cfg)
    device_id = str(ha_cfg.get("device_id", "")).strip()
    media_player = str(ha_cfg.get("media_player_entity", "")).strip()

    ha_client: HomeAssistantClient | None = None
    if token and (
        volume_level is not None
        or before_count > 0
        or after_count > 0
        or (isinstance(backend, audio_mod.BluetoothAudioBackend) and bool(device_id))
    ):
        ha_client = HomeAssistantClient(
            base_url=str(ha_cfg.get("url", "http://localhost:8123")),
            token=token,
        )

    if ha_client and device_id and isinstance(backend, audio_mod.BluetoothAudioBackend):
        backend.alexa_connect_fn = lambda cmd: ha_client.send_text_command(device_id, cmd)

    return ha_client, device_id, media_player


def _play_youtube_source(
    cfg: dict[str, Any],
    backend: audio_mod.AudioBackend,
    url: str,
    *,
    dry_run: bool,
    disconnect_after: bool | None,
    volume_level: float | None,
    sink_volume_percent: int | None,
    chimes_before: int,
    chimes_after: int,
    sound: str | None,
    allow_playlist: bool,
    keep_cache: bool | None,
    save_to: str | None,
    stop_event_fn,
    pause_event_fn=None,
    sleep_fn=None,
) -> dict[str, Any]:
    if sleep_fn is None:
        sleep_fn = time.sleep
    yt_cfg = (cfg.get("audio", {}) or {}).get("youtube", {}) or {}
    cache_dir = yt_mod.resolve_cache_dir(
        yt_cfg, repo_root=REPO_ROOT, save_to_override=save_to
    )
    audio_quality = str(yt_cfg.get("audio_quality", "0") or "0")
    embed_thumbnail = bool(yt_cfg.get("embed_thumbnail", True))
    embed_metadata = bool(yt_cfg.get("embed_metadata", True))
    download_timeout = max(30.0, float(yt_cfg.get("download_timeout_seconds", 300)))
    effective_keep_cache = (
        bool(yt_cfg.get("keep_cache", True)) if keep_cache is None else bool(keep_cache)
    )
    max_cache_files = yt_cfg.get("max_cache_files")

    chimes_cfg = cfg.get("chimes", {})
    chosen_sound = sound or str(chimes_cfg.get("sound", "amzn_sfx_doorbell_chime_01"))
    before_count = max(0, int(chimes_before))
    after_count = max(0, int(chimes_after))

    bt_device_name = getattr(backend, "device_name", backend.name)
    bt_mac = getattr(backend, "mac", "")
    bt_auto_connect = getattr(backend, "auto_connect", True)
    bt_restore_sink = getattr(backend, "restore_default_sink", True)
    effective_disconnect = (
        getattr(backend, "disconnect_after", True)
        if disconnect_after is None
        else bool(disconnect_after)
    )

    entries = yt_mod.resolve_url_entries(
        url,
        cache_dir,
        allow_playlist=allow_playlist,
        fetch_metadata_on_cache_hit=dry_run,
        timeout=min(download_timeout, 120.0),
        stop_event_fn=stop_event_fn,
    )

    plan: dict[str, Any] = {
        "is_url": True,
        "backend": backend.name,
        "source": url,
        "cache_dir": str(cache_dir),
        "allow_playlist": allow_playlist,
        "keep_cache": effective_keep_cache,
        "device_name": bt_device_name,
        "mac_address": bt_mac,
        "auto_connect": bt_auto_connect,
        "disconnect_after": effective_disconnect,
        "restore_default_sink": bt_restore_sink,
        "chimes_before": before_count,
        "chimes_after": after_count,
        "sound": chosen_sound,
        "echo_volume_level": volume_level,
        "entries": [
            {
                "url": e.url,
                "video_id": e.video_id,
                "title": e.title,
                "uploader": e.uploader,
                "duration_seconds": e.duration_seconds,
                "duration_label": audio_mod.format_duration(e.duration_seconds),
                "cached": e.cached_path is not None,
                "cached_path": str(e.cached_path) if e.cached_path else None,
            }
            for e in entries
        ],
        "played_tracks": [],
        "stopped_early": False,
    }
    if dry_run or not entries:
        if not entries:
            plan["stopped_early"] = True
        return plan

    first_track = yt_mod.fetch_or_get_cached_mp3(
        entries[0],
        cache_dir,
        audio_quality=audio_quality,
        embed_thumbnail=embed_thumbnail,
        embed_metadata=embed_metadata,
        timeout=download_timeout,
        stop_event_fn=stop_event_fn,
    )
    if first_track is None:
        plan["stopped_early"] = True
        return plan

    ha_client, device_id, media_player = _build_audio_ha_client(
        cfg,
        backend,
        volume_level=volume_level,
        before_count=before_count,
        after_count=after_count,
    )
    min_gap = max(0.5, float(chimes_cfg.get("min_call_gap_seconds", 1.5)))
    chime_dur = float(chimes_cfg.get("chime_duration_seconds", 3.5))

    if ha_client and volume_level is not None and media_player:
        ha_client.set_volume(media_player, float(volume_level))
        sleep_fn(min_gap)

    if ha_client and before_count > 0 and device_id:
        play_chimes(
            ha_client, device_id, chosen_sound, count=before_count,
            duration_seconds=chime_dur, min_gap_seconds=min_gap,
            sleep_fn=sleep_fn, wait_after_last=True,
        )

    stopped_early = False
    last_result: audio_mod.AudioPlaybackResult | None = None
    total_entries = len(entries)
    bt_connected_during_session = False

    try:
        for idx, entry in enumerate(entries):
            if stop_event_fn is not None and stop_event_fn():
                stopped_early = True
                break

            track = (
                first_track
                if idx == 0
                else yt_mod.fetch_or_get_cached_mp3(
                    entry,
                    cache_dir,
                    audio_quality=audio_quality,
                    embed_thumbnail=embed_thumbnail,
                    embed_metadata=embed_metadata,
                    timeout=download_timeout,
                    stop_event_fn=stop_event_fn,
                )
            )
            if track is None:
                stopped_early = True
                break

            is_last = idx == total_entries - 1
            track_disconnect = effective_disconnect if is_last else False

            LOG.info(
                "Playing track %d/%d (%s): %s",
                idx + 1,
                total_entries,
                "cached" if track.from_cache else "downloaded",
                track.title,
            )

            try:
                last_result = backend.play(
                    str(track.path),
                    disconnect_after=track_disconnect,
                    sink_volume_percent=sink_volume_percent,
                    stop_event_fn=stop_event_fn,
                    pause_event_fn=pause_event_fn,
                )
                bt_connected_during_session = True
                plan["played_tracks"].append(
                    {
                        "title": track.title,
                        "uploader": track.uploader,
                        "video_id": track.video_id,
                        "path": str(track.path),
                        "from_cache": track.from_cache,
                        "duration_seconds": last_result.duration_seconds,
                        "duration_label": audio_mod.format_duration(
                            last_result.duration_seconds
                        ),
                    }
                )
                if last_result.stopped_early:
                    stopped_early = True
                    break
            finally:
                if not effective_keep_cache and not track.from_cache:
                    try:
                        track.path.unlink(missing_ok=True)
                    except OSError:
                        pass
    finally:
        if (
            effective_disconnect
            and bt_connected_during_session
            and isinstance(backend, audio_mod.BluetoothAudioBackend)
            and (last_result is None or not last_result.disconnected_after)
            and backend.is_connected()
        ):
            try:
                backend.disconnect()
            except Exception as exc:  # noqa: BLE001
                LOG.warning("Failed to disconnect Bluetooth after playlist: %s", exc)

        if effective_keep_cache and max_cache_files:
            yt_mod.prune_cache(cache_dir, max_cache_files)

    if ha_client and after_count > 0 and device_id and not stopped_early:
        play_chimes(
            ha_client, device_id, chosen_sound, count=after_count,
            duration_seconds=chime_dur, min_gap_seconds=min_gap,
            sleep_fn=sleep_fn, wait_after_last=False,
        )

    plan["sink"] = last_result.sink if last_result else None
    plan["connected_by_us"] = last_result.connected_by_us if last_result else False
    plan["disconnected_after"] = (
        effective_disconnect if bt_connected_during_session else False
    )
    plan["stopped_early"] = stopped_early
    return plan


def play_audio_file(
    config_path: Path,
    audio_file: str,
    *,
    dry_run: bool = False,
    mac_override: str | None = None,
    disconnect_after: bool | None = None,
    volume_level: float | None = None,
    sink_volume_percent: int | None = None,
    chimes_before: int = 0,
    chimes_after: int = 0,
    sound: str | None = None,
    allow_playlist: bool = False,
    keep_cache: bool | None = None,
    save_to: str | None = None,
    stop_event_fn=None,
    pause_event_fn=None,
    sleep_fn=None,
) -> dict[str, Any]:
    """Stream a local audio file or YouTube URL/playlist to the configured Echo backend."""
    if sleep_fn is None:
        sleep_fn = time.sleep
    cfg = load_config(config_path)
    backend = audio_mod.create_audio_backend(cfg, mac_override=mac_override)

    if yt_mod.is_url(audio_file):
        return _play_youtube_source(
            cfg,
            backend,
            audio_file,
            dry_run=dry_run,
            disconnect_after=disconnect_after,
            volume_level=volume_level,
            sink_volume_percent=sink_volume_percent,
            chimes_before=chimes_before,
            chimes_after=chimes_after,
            sound=sound,
            allow_playlist=allow_playlist,
            keep_cache=keep_cache,
            save_to=save_to,
            stop_event_fn=stop_event_fn,
            pause_event_fn=pause_event_fn,
            sleep_fn=sleep_fn,
        )

    plan = backend.describe_plan(
        audio_file,
        disconnect_after=disconnect_after,
        sink_volume_percent=sink_volume_percent,
    )
    plan["is_url"] = False

    chimes_cfg = cfg.get("chimes", {})
    chosen_sound = sound or str(chimes_cfg.get("sound", "amzn_sfx_doorbell_chime_01"))
    before_count = max(0, int(chimes_before))
    after_count = max(0, int(chimes_after))

    plan["chimes_before"] = before_count
    plan["chimes_after"] = after_count
    plan["sound"] = chosen_sound
    plan["echo_volume_level"] = volume_level

    if dry_run:
        return plan

    ha_client, device_id, media_player = _build_audio_ha_client(
        cfg,
        backend,
        volume_level=volume_level,
        before_count=before_count,
        after_count=after_count,
    )
    min_gap = max(0.5, float(chimes_cfg.get("min_call_gap_seconds", 1.5)))
    chime_dur = float(chimes_cfg.get("chime_duration_seconds", 3.5))

    if ha_client and volume_level is not None and media_player:
        ha_client.set_volume(media_player, float(volume_level))
        sleep_fn(min_gap)

    if ha_client and before_count > 0 and device_id:
        play_chimes(
            ha_client, device_id, chosen_sound, count=before_count,
            duration_seconds=chime_dur, min_gap_seconds=min_gap,
            sleep_fn=sleep_fn, wait_after_last=True,
        )

    result = backend.play(
        audio_file,
        disconnect_after=disconnect_after,
        sink_volume_percent=sink_volume_percent,
        stop_event_fn=stop_event_fn,
        pause_event_fn=pause_event_fn,
    )

    if ha_client and after_count > 0 and device_id and not result.stopped_early:
        play_chimes(
            ha_client, device_id, chosen_sound, count=after_count,
            duration_seconds=chime_dur, min_gap_seconds=min_gap,
            sleep_fn=sleep_fn, wait_after_last=False,
        )

    plan["sink"] = result.sink
    plan["connected_by_us"] = result.connected_by_us
    plan["disconnected_after"] = result.disconnected_after
    plan["stopped_early"] = result.stopped_early
    return plan
