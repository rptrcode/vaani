"""Pydantic request and response schemas for the Vaani WebUI API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# View 1: YouTube, Playlists, Queue, Cache & Settings
# ---------------------------------------------------------------------------


class YouTubeAddRequest(BaseModel):
    url: str = Field(..., min_length=4, description="YouTube video or playlist URL")
    allow_playlist: bool = Field(
        default=False,
        description="Expand playlist URLs into individual tracks",
    )
    mode: Literal["enqueue", "play_next", "play_now", "download_only"] = Field(
        default="enqueue",
        description="How to handle the added URL(s)",
    )
    keep_cache: bool | None = Field(
        default=None,
        description="Override audio.youtube.keep_cache for these item(s)",
    )
    playlist_id: int | None = Field(
        default=None,
        description="Optional saved playlist ID to also append resolved items to",
    )
    volume_level: float | None = Field(default=None, ge=0.0, le=1.0)
    sink_volume_percent: int | None = Field(default=None, ge=0, le=150)
    chimes_before: int = Field(default=0, ge=0, le=10)
    chimes_after: int = Field(default=0, ge=0, le=10)
    tags: list[str] = Field(default_factory=list, description="Optional tags to assign to added track(s)")


class YouTubeResolveRequest(BaseModel):
    url: str = Field(..., min_length=4)
    allow_playlist: bool = False


class QueueEnqueueItem(BaseModel):
    source_type: Literal["youtube", "cached", "local"]
    source: str = Field(..., min_length=1)
    title: str | None = None
    uploader: str = ""
    video_id: str = ""
    duration_seconds: float | None = None
    local_path: str = ""
    keep_cache: bool = True
    volume_level: float | None = Field(default=None, ge=0.0, le=1.0)
    sink_volume_percent: int | None = Field(default=None, ge=0, le=150)
    chimes_before: int = Field(default=0, ge=0, le=10)
    chimes_after: int = Field(default=0, ge=0, le=10)
    tags: list[str] = Field(default_factory=list)


class QueueAddRequest(BaseModel):
    items: list[QueueEnqueueItem] = Field(..., min_length=1)
    mode: Literal["enqueue", "play_next", "play_now"] = "enqueue"


class QueueReorderRequest(BaseModel):
    ordered_ids: list[int] = Field(..., min_length=1)


class QueueMoveRequest(BaseModel):
    direction: Literal["up", "down", "top"]


class QueueClearRequest(BaseModel):
    scope: Literal["all", "completed", "pending"] = "all"


class QueueControlSettingsUpdate(BaseModel):
    repeat_mode: Literal["off", "all", "one"] | None = None
    shuffle: bool | None = None
    keep_connected_between_tracks: bool | None = None
    auto_play_on_enqueue: bool | None = None


class PlaylistCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)


class PlaylistUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)


class PlaylistAddItemRequest(BaseModel):
    source_type: Literal["youtube", "cached", "local"] = "youtube"
    source: str = Field(..., min_length=1)
    title: str | None = None
    uploader: str = ""
    video_id: str = ""
    duration_seconds: float | None = None
    allow_playlist: bool = False


class PlaylistPlayRequest(BaseModel):
    replace_queue: bool = True
    shuffle: bool = False
    start_playback: bool = True


class CacheDeleteRequest(BaseModel):
    paths: list[str] = Field(..., min_length=1)
    remove_from_queue: bool = True
    remove_from_playlists: bool = False


class CachePruneRequest(BaseModel):
    max_files: int = Field(..., ge=1, le=10000)


class YouTubeSettingsUpdate(BaseModel):
    cache_dir: str | None = None
    audio_quality: str | None = None
    embed_thumbnail: bool | None = None
    embed_metadata: bool | None = None
    keep_cache: bool | None = None
    max_cache_files: int | None = Field(default=None, ge=1, le=100000)
    clear_max_cache_files: bool = False
    download_timeout_seconds: int | None = Field(default=None, ge=30, le=3600)
    # Queue / player UI settings bundled for convenience
    repeat_mode: Literal["off", "all", "one"] | None = None
    shuffle: bool | None = None
    keep_connected_between_tracks: bool | None = None
    auto_play_on_enqueue: bool | None = None


# ---------------------------------------------------------------------------
# View 2: Kids Science News (Messages, Timer, Sources, Chimes, Controls)
# ---------------------------------------------------------------------------


class NewsStartRequest(BaseModel):
    play_immediately: bool = False


class NewsPlayNowRequest(BaseModel):
    dry_run: bool = False
    skip_announcement: bool = False
    no_chimes: bool = False
    chimes_before: int | None = Field(default=None, ge=0, le=10)
    chimes_before_outro: int | None = Field(default=None, ge=0, le=10)
    chimes_after: int | None = Field(default=None, ge=0, le=10)
    sound: str | None = None


class SpeakCustomRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    dry_run: bool = False
    chimes_before: int = Field(default=0, ge=0, le=10)
    chimes_after: int = Field(default=0, ge=0, le=10)
    sound: str | None = None


class FeedTestRequest(BaseModel):
    url: str = Field(..., min_length=4)
    timeout_seconds: int = Field(default=10, ge=2, le=60)


class QuietHoursConfig(BaseModel):
    enabled: bool = False
    after: str = "08:00:00"
    before: str = "21:00:00"


class ActiveScheduleBlock(BaseModel):
    name: str = ""
    start: str = "06:00"
    end: str = "23:00"
    at_minutes: list[int] = Field(default_factory=lambda: [0])


class ScheduleConfigUpdate(BaseModel):
    interval_minutes: int | None = Field(default=None, ge=1, le=1440)
    at_minutes: list[int] | None = None
    align_to_minute: int | None = Field(default=None, ge=0, le=59)
    active_schedules: list[ActiveScheduleBlock] | None = None
    quiet_hours: QuietHoursConfig | None = None


class AnnouncementsConfigUpdate(BaseModel):
    announce_time: bool | None = None
    announce_next_update: bool | None = None
    selection_mode: Literal["rotate", "random"] | None = None
    pool: list[str] | None = None


class NewsSourcesConfigUpdate(BaseModel):
    stories_per_play: int | None = Field(default=None, ge=1, le=20)
    shuffle_stories: bool | None = None
    pause_between_stories_seconds: float | None = Field(default=None, ge=0.0, le=30.0)
    max_chars: int | None = Field(default=None, ge=250, le=8000)
    cache_refresh_hours: float | None = Field(default=None, ge=0.5, le=168.0)
    max_cached_stories: int | None = Field(default=None, ge=5, le=1000)
    timeout_seconds: int | None = Field(default=None, ge=2, le=60)
    intro_text: list[str] | str | None = None
    outro_text: list[str] | str | None = None
    feeds: list[str] | None = None


class ChimesConfigUpdate(BaseModel):
    enabled: bool | None = None
    sound: str | None = None
    chime_duration_seconds: float | None = Field(default=None, ge=0.5, le=15.0)
    min_call_gap_seconds: float | None = Field(default=None, ge=0.5, le=10.0)
    before_intro: int | None = Field(default=None, ge=0, le=5)
    before_outro: int | None = Field(default=None, ge=0, le=5)
    after_outro: int | None = Field(default=None, ge=0, le=5)
    speech_rate: str | None = None
    speech_words_per_second: float | None = Field(default=None, ge=0.5, le=6.0)
    speech_buffer_seconds: float | None = Field(default=None, ge=0.0, le=20.0)


class NewsFullConfigUpdate(BaseModel):
    schedule: ScheduleConfigUpdate | None = None
    announcements: AnnouncementsConfigUpdate | None = None
    news: NewsSourcesConfigUpdate | None = None
    chimes: ChimesConfigUpdate | None = None


# ---------------------------------------------------------------------------
# View 3: Local File Playback & Global / Bluetooth / Home Assistant Settings
# ---------------------------------------------------------------------------


class LocalDirCreateRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=100)
    path: str = Field(..., min_length=1)


class LocalPlayRequest(BaseModel):
    file_path: str = Field(..., min_length=1)
    mode: Literal["play_now", "enqueue", "play_next", "dry_run"] = "play_now"
    mac_override: str | None = None
    disconnect_after: bool | None = None
    volume_level: float | None = Field(default=None, ge=0.0, le=1.0)
    sink_volume_percent: int | None = Field(default=None, ge=0, le=150)
    chimes_before: int = Field(default=0, ge=0, le=10)
    chimes_after: int = Field(default=0, ge=0, le=10)
    sound: str | None = None


class BluetoothConfigUpdate(BaseModel):
    mac_address: str | None = None
    device_name: str | None = None
    auto_connect: bool | None = None
    disconnect_after: bool | None = None
    connect_timeout_seconds: float | None = Field(default=None, ge=3.0, le=120.0)
    connect_retries: int | None = Field(default=None, ge=1, le=10)
    sink_wait_seconds: float | None = Field(default=None, ge=1.0, le=60.0)
    post_connect_delay_seconds: float | None = Field(default=None, ge=0.0, le=30.0)
    restore_default_sink: bool | None = None
    sink_volume_percent: int | None = Field(default=None, ge=0, le=150)
    clear_sink_volume: bool = False
    alexa_connect_command: str | None = None


class HomeAssistantConfigUpdate(BaseModel):
    url: str | None = None
    token: str | None = None
    token_env: str | None = None
    device_id: str | None = None
    announce_entity: str | None = None
    speak_entity: str | None = None
    media_player_entity: str | None = None
    volume_level: float | None = Field(default=None, ge=0.0, le=1.0)
    clear_volume_level: bool = False


class AudioAndGlobalSettingsUpdate(BaseModel):
    backend: Literal["bluetooth", "mymedia", "plex", "alexa_skill"] | None = None
    bluetooth: BluetoothConfigUpdate | None = None
    home_assistant: HomeAssistantConfigUpdate | None = None


class GenericMessageResponse(BaseModel):
    ok: bool = True
    message: str = ""
    data: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# View 4: Alexa Echo Control (Text Commands, Switches, Weather, Alarms, Settings)
# ---------------------------------------------------------------------------


class AlexaTextCommandRequest(BaseModel):
    command: str = Field(..., min_length=1, max_length=500)
    dry_run: bool = False
    device_id: str | None = None
    chimes_before: int | None = Field(default=None, ge=0, le=5)
    sound: str | None = None


class AlexaPresetTriggerRequest(BaseModel):
    action: Literal["on", "off", "run"] = "run"
    dry_run: bool = False


class AlexaAlarmRequest(BaseModel):
    kind: Literal["alarm", "timer", "reminder"] = "alarm"
    time: str | None = Field(
        default=None,
        description="24h HH:MM or 12h time string for alarms/reminders (e.g. '07:30')",
    )
    recurrence: Literal["once", "every day", "weekdays", "weekends"] = "once"
    duration_minutes: int | None = Field(default=None, ge=0, le=1440)
    duration_seconds: int | None = Field(default=None, ge=0, le=59)
    label: str = Field(default="", max_length=150)
    dry_run: bool = False


class AlexaWeatherRequest(BaseModel):
    mode: Literal["current", "today", "tomorrow", "weekend"] = "current"
    location: str | None = None
    dry_run: bool = False


class AlexaVolumeRequest(BaseModel):
    volume_level: float = Field(..., ge=0.0, le=1.0)
    dry_run: bool = False


class AlexaSoundRequest(BaseModel):
    sound: str | None = None
    count: int = Field(default=1, ge=1, le=5)
    dry_run: bool = False


class AlexaPresetCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    category: Literal["switch", "weather", "alarm", "media", "routine", "custom"] = "custom"
    command_text: str = Field(..., min_length=1, max_length=500)
    off_command_text: str = Field(default="", max_length=500)
    icon: str = Field(default="⚡", max_length=12)


class AlexaPresetUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    category: Literal["switch", "weather", "alarm", "media", "routine", "custom"] | None = None
    command_text: str | None = Field(default=None, min_length=1, max_length=500)
    off_command_text: str | None = Field(default=None, max_length=500)
    icon: str | None = Field(default=None, max_length=12)


class AlexaControlSettingsUpdate(BaseModel):
    # Config.json Home Assistant / Chime fields relevant to Alexa Control
    device_id: str | None = None
    media_player_entity: str | None = None
    announce_entity: str | None = None
    speak_entity: str | None = None
    volume_level: float | None = Field(default=None, ge=0.0, le=1.0)
    clear_volume_level: bool = False
    chime_sound: str | None = None
    # SQLite ui_settings Alexa Control preferences
    alexa_default_weather_location: str | None = None
    alexa_default_chime_before: int | None = Field(default=None, ge=0, le=5)
    alexa_confirm_destructive: bool | None = None
    alexa_command_prefix: str | None = None


class ScheduledAlarmCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    time_hm: str = Field(..., pattern=r"^\d{2}:\d{2}$", description="24h HH:MM time (IST)")
    recurrence: Literal["once", "daily", "weekdays", "weekends", "custom"] = "daily"
    days_of_week: str = Field(
        default="",
        description="Comma-separated weekday indices 0=Mon..6=Sun when recurrence='custom'",
    )
    enabled: bool = True
    notification_message: str = Field(default="", max_length=1500)
    notify_mode: Literal["speak", "announce", "none"] = "speak"
    chimes_before: int = Field(default=1, ge=0, le=5)
    chimes_after: int = Field(default=0, ge=0, le=5)
    chime_sound: str = Field(default="", max_length=120)
    volume_level: float | None = Field(default=None, ge=0.0, le=1.0)
    alexa_command: str = Field(default="", max_length=500)
    audio_source: str = Field(default="", max_length=1000)


class ScheduledAlarmUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    time_hm: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    recurrence: Literal["once", "daily", "weekdays", "weekends", "custom"] | None = None
    days_of_week: str | None = None
    enabled: bool | None = None
    notification_message: str | None = Field(default=None, max_length=1500)
    notify_mode: Literal["speak", "announce", "none"] | None = None
    chimes_before: int | None = Field(default=None, ge=0, le=5)
    chimes_after: int | None = Field(default=None, ge=0, le=5)
    chime_sound: str | None = Field(default=None, max_length=120)
    volume_level: float | None = Field(default=None, ge=0.0, le=1.0)
    clear_volume_level: bool = False
    alexa_command: str | None = Field(default=None, max_length=500)
    audio_source: str | None = Field(default=None, max_length=1000)


class ScheduledAlarmTriggerRequest(BaseModel):
    dry_run: bool = False
    background: bool = True


class ScheduledAlarmImportRequest(BaseModel):
    alarms: list[ScheduledAlarmCreateRequest] = Field(..., min_length=1)
    replace_existing: bool = False


class AlarmSchedulerToggleRequest(BaseModel):
    enabled: bool


# ---------------------------------------------------------------------------
# Media Tags (YouTube, Cached Music, Playlists & Local Playback)
# ---------------------------------------------------------------------------


class TagCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    color: str = Field(default="", max_length=32)


class TagUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    color: str | None = Field(default=None, max_length=32)


class MediaTagTarget(BaseModel):
    source_type: Literal["youtube", "cached", "local"]
    source: str = Field(..., min_length=1)
    title: str = ""
    uploader: str = ""
    video_id: str = ""
    local_path: str = ""
    duration_seconds: float | None = None
    media_key: str | None = None


class MediaTagAssignRequest(MediaTagTarget):
    tags: list[str] = Field(..., min_length=1)


class MediaTagBulkAssignRequest(BaseModel):
    items: list[MediaTagTarget] = Field(..., min_length=1)
    tags: list[str] = Field(..., min_length=1)


class MediaTagRemoveRequest(BaseModel):
    media_key: str = Field(..., min_length=1)
    tag_id: int | None = None
    tag_name: str | None = None


class TagPlayRequest(BaseModel):
    replace_queue: bool = True
    shuffle: bool = False
    start_playback: bool = True
    source_type: Literal["youtube", "cached", "local"] | None = None
