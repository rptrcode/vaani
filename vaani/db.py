"""SQLite persistence layer for the Vaani WebUI.

Stores structured relational state that complements ``config.json``:
  - ``queue_items``: Ordered audio playback queue (YouTube URLs, cached tracks, local files).
  - ``playlists`` & ``playlist_items``: User-created reusable playlists.
  - ``playback_history``: Audit log of played tracks, news briefings, and custom TTS messages.
  - ``local_library_dirs``: Bookmarked local audio folders for the Local File Playback view.
  - ``ui_settings``: Key-value preferences (repeat mode, shuffle, queue behavior, etc.).

Design choices:
  - Pure Python ``sqlite3`` standard library (zero ORM boilerplate, easy to inspect/migrate).
  - WAL journal mode + explicit write lock for safe concurrent access from FastAPI and the
    background QueueWorker thread.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from vaani.core import youtube as yt_mod

SCHEMA_VERSION = 4

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS queue_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    position INTEGER NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type IN ('youtube', 'cached', 'local')),
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    uploader TEXT DEFAULT '',
    video_id TEXT DEFAULT '',
    duration_seconds REAL,
    local_path TEXT DEFAULT '',
    keep_cache INTEGER NOT NULL DEFAULT 1,
    volume_level REAL,
    sink_volume_percent INTEGER,
    chimes_before INTEGER NOT NULL DEFAULT 0,
    chimes_after INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'playing', 'played', 'failed', 'skipped')),
    error_message TEXT DEFAULT '',
    added_at TEXT NOT NULL,
    played_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_queue_status_pos
    ON queue_items(status, position, id);

CREATE TABLE IF NOT EXISTS playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS playlist_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    source_type TEXT NOT NULL CHECK(source_type IN ('youtube', 'cached', 'local')),
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    uploader TEXT DEFAULT '',
    video_id TEXT DEFAULT '',
    duration_seconds REAL,
    added_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_playlist_items_order
    ON playlist_items(playlist_id, position, id);

CREATE TABLE IF NOT EXISTS playback_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL CHECK(category IN ('youtube', 'cached', 'local', 'news', 'tts', 'alexa')),
    title TEXT NOT NULL,
    source TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'completed',
    details TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_history_created
    ON playback_history(created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS local_library_dirs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alexa_presets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'custom'
        CHECK(category IN ('switch', 'weather', 'alarm', 'media', 'routine', 'custom')),
    command_text TEXT NOT NULL,
    off_command_text TEXT DEFAULT '',
    icon TEXT DEFAULT '⚡',
    position INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_alexa_presets_order
    ON alexa_presets(category, position, id);

CREATE TABLE IF NOT EXISTS scheduled_alarms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    time_hm TEXT NOT NULL,
    recurrence TEXT NOT NULL DEFAULT 'daily'
        CHECK(recurrence IN ('once', 'daily', 'weekdays', 'weekends', 'custom')),
    days_of_week TEXT DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    notification_message TEXT DEFAULT '',
    notify_mode TEXT NOT NULL DEFAULT 'speak'
        CHECK(notify_mode IN ('speak', 'announce', 'none')),
    chimes_before INTEGER NOT NULL DEFAULT 1,
    chimes_after INTEGER NOT NULL DEFAULT 0,
    chime_sound TEXT DEFAULT '',
    volume_level REAL,
    alexa_command TEXT DEFAULT '',
    audio_source TEXT DEFAULT '',
    last_triggered_key TEXT DEFAULT '',
    last_triggered_at TEXT,
    last_status TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_scheduled_alarms_enabled_time
    ON scheduled_alarms(enabled, time_hm);

CREATE TABLE IF NOT EXISTS ui_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tags (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    color TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_items (
    media_key TEXT PRIMARY KEY,
    source_type TEXT NOT NULL CHECK(source_type IN ('youtube', 'cached', 'local')),
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    uploader TEXT DEFAULT '',
    video_id TEXT DEFAULT '',
    local_path TEXT DEFAULT '',
    duration_seconds REAL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_item_tags (
    media_key TEXT NOT NULL REFERENCES media_items(media_key) ON DELETE CASCADE,
    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (media_key, tag_id)
);

CREATE INDEX IF NOT EXISTS idx_media_item_tags_tag
    ON media_item_tags(tag_id, media_key);
"""

DEFAULT_UI_SETTINGS: dict[str, Any] = {
    "repeat_mode": "off",  # 'off' | 'all' | 'one'
    "shuffle": False,
    "keep_connected_between_tracks": True,
    "auto_play_on_enqueue": False,
    # Alexa Control defaults
    "alexa_default_weather_location": "",
    "alexa_default_chime_before": 0,
    "alexa_confirm_destructive": True,
    "alexa_command_prefix": "",
    "alarm_scheduler_enabled": True,
    "news_scheduler_enabled": True,
}

DEFAULT_ALEXA_PRESETS: list[dict[str, Any]] = [
    {
        "name": "Living Room Light",
        "category": "switch",
        "command_text": "turn on living room light",
        "off_command_text": "turn off living room light",
        "icon": "💡",
    },
    {
        "name": "Bedroom Lamp",
        "category": "switch",
        "command_text": "turn on bedroom lamp",
        "off_command_text": "turn off bedroom lamp",
        "icon": "💡",
    },
    {
        "name": "Announce Weather",
        "category": "weather",
        "command_text": "what is the weather today",
        "off_command_text": "",
        "icon": "🌤",
    },
    {
        "name": "Tomorrow's Forecast",
        "category": "weather",
        "command_text": "what is the weather forecast for tomorrow",
        "off_command_text": "",
        "icon": "🌦",
    },
    {
        "name": "Current Time",
        "category": "weather",
        "command_text": "what time is it",
        "off_command_text": "",
        "icon": "🕒",
    },
    {
        "name": "List Alarms",
        "category": "alarm",
        "command_text": "what are my alarms",
        "off_command_text": "",
        "icon": "⏰",
    },
    {
        "name": "Cancel All Alarms",
        "category": "alarm",
        "command_text": "cancel all alarms",
        "off_command_text": "",
        "icon": "🔕",
    },
    {
        "name": "Stop Alarm / Timer",
        "category": "alarm",
        "command_text": "stop",
        "off_command_text": "",
        "icon": "⏹",
    },
    {
        "name": "Connect Bluetooth",
        "category": "routine",
        "command_text": "connect bluetooth",
        "off_command_text": "",
        "icon": "📡",
    },
    {
        "name": "Disconnect Bluetooth",
        "category": "routine",
        "command_text": "disconnect bluetooth",
        "off_command_text": "",
        "icon": "🔌",
    },
    {
        "name": "Good Morning",
        "category": "routine",
        "command_text": "good morning",
        "off_command_text": "",
        "icon": "☀",
    },
    {
        "name": "Good Night",
        "category": "routine",
        "command_text": "good night",
        "off_command_text": "",
        "icon": "🌙",
    },
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_tag_name(raw: str) -> str:
    """Trim and collapse whitespace for tag names."""
    return " ".join(str(raw or "").strip().split())


def parse_tag_list(raw: str | list[str] | None) -> list[str]:
    """Normalize and deduplicate tag names (case-insensitively) while preserving order."""
    if raw is None:
        return []
    parts: list[str] = []
    if isinstance(raw, str):
        parts = raw.split(",")
    else:
        for entry in raw:
            if isinstance(entry, str):
                parts.extend(entry.split(","))
            elif entry is not None:
                parts.append(str(entry))

    seen: set[str] = set()
    cleaned: list[str] = []
    for part in parts:
        name = normalize_tag_name(part)
        if not name:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(name[:60])
    return cleaned


def canonical_media_key(
    source_type: str,
    source: str,
    *,
    local_path: str = "",
    video_id: str = "",
) -> str:
    """Compute a stable canonical key for tagging YouTube, cached, and local media."""
    st = str(source_type or "").strip().lower()
    vid = str(video_id or "").strip()
    src = str(source or "").strip()
    lp = str(local_path or "").strip()

    if not vid and st == "youtube" and src:
        vid = yt_mod.extract_youtube_video_id(src) or ""

    if vid and st in {"youtube", "cached"}:
        return f"yt:{vid}"

    if st in {"local", "cached"}:
        target = lp or src
        if target:
            try:
                return f"file:{Path(target).expanduser().resolve()}"
            except OSError:
                return f"file:{target}"

    if src:
        return f"url:{src}"
    raise ValueError("Cannot compute media_key without source, local_path, or video_id.")


class Database:
    """Thread-safe SQLite repository for WebUI state."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path).resolve()
        self._lock = threading.RLock()
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=15.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        return conn

    @contextmanager
    def session(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def init_db(self) -> None:
        with self.session() as conn:
            conn.executescript(SCHEMA_SQL)

            # Migrate v1 playback_history CHECK constraint to allow 'alexa' category
            ver_row = conn.execute(
                "SELECT value FROM schema_meta WHERE key = 'version'"
            ).fetchone()
            prev_ver = int(ver_row["value"]) if ver_row else 0
            if 0 < prev_ver < 2:
                conn.executescript(
                    """
                    CREATE TABLE playback_history_v2 (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        category TEXT NOT NULL CHECK(category IN ('youtube', 'cached', 'local', 'news', 'tts', 'alexa')),
                        title TEXT NOT NULL,
                        source TEXT DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'completed',
                        details TEXT DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    INSERT INTO playback_history_v2(id, category, title, source, status, details, created_at)
                        SELECT id, category, title, source, status, details, created_at FROM playback_history;
                    DROP TABLE playback_history;
                    ALTER TABLE playback_history_v2 RENAME TO playback_history;
                    CREATE INDEX IF NOT EXISTS idx_history_created
                        ON playback_history(created_at DESC, id DESC);
                    """
                )

            conn.execute(
                "INSERT OR REPLACE INTO schema_meta(key, value) VALUES('version', ?)",
                (str(SCHEMA_VERSION),),
            )
            now = utc_now_iso()
            for key, default_val in DEFAULT_UI_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO ui_settings(key, value, updated_at) VALUES(?, ?, ?)",
                    (key, json.dumps(default_val), now),
                )
            # Seed default Alexa presets on first initialization
            preset_count = conn.execute("SELECT COUNT(*) FROM alexa_presets").fetchone()[0]
            if preset_count == 0:
                for pos, p in enumerate(DEFAULT_ALEXA_PRESETS, start=1):
                    conn.execute(
                        """
                        INSERT INTO alexa_presets(
                            name, category, command_text, off_command_text, icon, position, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            p["name"],
                            p["category"],
                            p["command_text"],
                            p.get("off_command_text", ""),
                            p.get("icon", "⚡"),
                            pos,
                            now,
                        ),
                    )
            # Recover any stale 'playing' items left behind by a previous process crash
            conn.execute(
                "UPDATE queue_items SET status = 'pending' WHERE status = 'playing'"
            )

    def seed_default_local_dirs(self, candidates: list[tuple[str, Path]]) -> None:
        """Seed initial local directory bookmarks if table is empty."""
        with self.session() as conn:
            count = conn.execute("SELECT COUNT(*) FROM local_library_dirs").fetchone()[0]
            if count > 0:
                return
            now = utc_now_iso()
            for label, path in candidates:
                resolved = str(path.expanduser().resolve())
                conn.execute(
                    "INSERT OR IGNORE INTO local_library_dirs(label, path, created_at) "
                    "VALUES(?, ?, ?)",
                    (label, resolved, now),
                )

    # ------------------------------------------------------------------
    # UI Settings
    # ------------------------------------------------------------------

    def get_ui_settings(self) -> dict[str, Any]:
        result = dict(DEFAULT_UI_SETTINGS)
        with self.session() as conn:
            rows = conn.execute("SELECT key, value FROM ui_settings").fetchall()
            for row in rows:
                try:
                    result[row["key"]] = json.loads(row["value"])
                except json.JSONDecodeError:
                    result[row["key"]] = row["value"]
        return result

    def set_ui_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        with self.session() as conn:
            for key, val in updates.items():
                if val is None:
                    continue
                conn.execute(
                    "INSERT OR REPLACE INTO ui_settings(key, value, updated_at) "
                    "VALUES(?, ?, ?)",
                    (key, json.dumps(val), now),
                )
        return self.get_ui_settings()

    # ------------------------------------------------------------------
    # Playback Queue
    # ------------------------------------------------------------------

    def list_queue(self, include_history: bool = True) -> list[dict[str, Any]]:
        with self.session() as conn:
            if include_history:
                rows = conn.execute(
                    "SELECT * FROM queue_items ORDER BY position ASC, id ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM queue_items WHERE status IN ('pending', 'playing') "
                    "ORDER BY position ASC, id ASC"
                ).fetchall()
            return [dict(r) for r in rows]

    def get_queue_item(self, item_id: int) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM queue_items WHERE id = ?", (item_id,)
            ).fetchone()
            return dict(row) if row else None

    def get_playing_queue_item(self) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM queue_items WHERE status = 'playing' "
                "ORDER BY position ASC, id ASC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def get_next_pending_item(self, shuffle: bool = False) -> dict[str, Any] | None:
        with self.session() as conn:
            order_clause = "RANDOM()" if shuffle else "position ASC, id ASC"
            row = conn.execute(
                f"SELECT * FROM queue_items WHERE status = 'pending' "
                f"ORDER BY {order_clause} LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def enqueue_items(
        self,
        items: list[dict[str, Any]],
        *,
        play_next: bool = False,
        replace_queue: bool = False,
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        inserted_ids: list[int] = []
        with self.session() as conn:
            if replace_queue:
                conn.execute("DELETE FROM queue_items")

            if play_next:
                # Place right after any currently playing item (or at start)
                playing_row = conn.execute(
                    "SELECT position FROM queue_items WHERE status = 'playing' "
                    "ORDER BY position ASC LIMIT 1"
                ).fetchone()
                base_pos = (playing_row["position"] + 1) if playing_row else 1
                shift = len(items)
                conn.execute(
                    "UPDATE queue_items SET position = position + ? "
                    "WHERE position >= ? AND status != 'playing'",
                    (shift, base_pos),
                )
                next_pos = base_pos
            else:
                max_row = conn.execute(
                    "SELECT COALESCE(MAX(position), 0) AS max_pos FROM queue_items"
                ).fetchone()
                next_pos = int(max_row["max_pos"]) + 1

            for item in items:
                cur = conn.execute(
                    """
                    INSERT INTO queue_items(
                        position, source_type, source, title, uploader, video_id,
                        duration_seconds, local_path, keep_cache, volume_level,
                        sink_volume_percent, chimes_before, chimes_after, status,
                        error_message, added_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', '', ?)
                    """,
                    (
                        next_pos,
                        item["source_type"],
                        item["source"],
                        item.get("title") or item["source"],
                        item.get("uploader") or "",
                        item.get("video_id") or "",
                        item.get("duration_seconds"),
                        item.get("local_path") or "",
                        1 if item.get("keep_cache", True) else 0,
                        item.get("volume_level"),
                        item.get("sink_volume_percent"),
                        int(item.get("chimes_before", 0) or 0),
                        int(item.get("chimes_after", 0) or 0),
                        now,
                    ),
                )
                inserted_ids.append(int(cur.lastrowid))
                next_pos += 1

            self._normalize_queue_positions(conn)
            placeholders = ",".join("?" for _ in inserted_ids)
            if not placeholders:
                return []
            rows = conn.execute(
                f"SELECT * FROM queue_items WHERE id IN ({placeholders}) "
                "ORDER BY position ASC, id ASC",
                inserted_ids,
            ).fetchall()
            return [dict(r) for r in rows]

    def _normalize_queue_positions(self, conn: sqlite3.Connection) -> None:
        rows = conn.execute(
            "SELECT id FROM queue_items ORDER BY position ASC, id ASC"
        ).fetchall()
        for idx, row in enumerate(rows, start=1):
            conn.execute(
                "UPDATE queue_items SET position = ? WHERE id = ?",
                (idx, row["id"]),
            )

    def update_queue_item_status(
        self,
        item_id: int,
        status: str,
        *,
        error_message: str = "",
        local_path: str | None = None,
        title: str | None = None,
        uploader: str | None = None,
        duration_seconds: float | None = None,
    ) -> dict[str, Any] | None:
        with self.session() as conn:
            fields = ["status = ?", "error_message = ?"]
            params: list[Any] = [status, error_message]
            if status in {"played", "failed", "skipped"}:
                fields.append("played_at = ?")
                params.append(utc_now_iso())
            if local_path is not None:
                fields.append("local_path = ?")
                params.append(local_path)
            if title is not None:
                fields.append("title = ?")
                params.append(title)
            if uploader is not None:
                fields.append("uploader = ?")
                params.append(uploader)
            if duration_seconds is not None:
                fields.append("duration_seconds = ?")
                params.append(duration_seconds)
            params.append(item_id)
            conn.execute(
                f"UPDATE queue_items SET {', '.join(fields)} WHERE id = ?",
                params,
            )
            row = conn.execute(
                "SELECT * FROM queue_items WHERE id = ?", (item_id,)
            ).fetchone()
            return dict(row) if row else None

    def reset_played_to_pending(self) -> int:
        """Reset played/skipped/failed items back to pending (for repeat-all or replay)."""
        with self.session() as conn:
            cur = conn.execute(
                "UPDATE queue_items SET status = 'pending', error_message = '' "
                "WHERE status IN ('played', 'skipped', 'failed')"
            )
            return cur.rowcount

    def requeue_item(self, item_id: int, *, move_to_front: bool = False) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM queue_items WHERE id = ?", (item_id,)
            ).fetchone()
            if not row:
                return None
            if move_to_front:
                conn.execute(
                    "UPDATE queue_items SET position = position + 1 WHERE status != 'playing'"
                )
                playing_row = conn.execute(
                    "SELECT position FROM queue_items WHERE status = 'playing' LIMIT 1"
                ).fetchone()
                new_pos = (playing_row["position"] + 1) if playing_row else 1
                conn.execute(
                    "UPDATE queue_items SET status = 'pending', error_message = '', position = ? "
                    "WHERE id = ?",
                    (new_pos, item_id),
                )
                self._normalize_queue_positions(conn)
            else:
                conn.execute(
                    "UPDATE queue_items SET status = 'pending', error_message = '' WHERE id = ?",
                    (item_id,),
                )
            updated = conn.execute(
                "SELECT * FROM queue_items WHERE id = ?", (item_id,)
            ).fetchone()
            return dict(updated) if updated else None

    def reorder_queue(self, ordered_ids: list[int]) -> list[dict[str, Any]]:
        with self.session() as conn:
            existing_rows = conn.execute(
                "SELECT id FROM queue_items ORDER BY position ASC, id ASC"
            ).fetchall()
            existing_ids = [int(r["id"]) for r in existing_rows]
            seen: set[int] = set()
            final_order: list[int] = []
            for item_id in ordered_ids:
                if item_id in existing_ids and item_id not in seen:
                    final_order.append(item_id)
                    seen.add(item_id)
            for item_id in existing_ids:
                if item_id not in seen:
                    final_order.append(item_id)
            for pos, item_id in enumerate(final_order, start=1):
                conn.execute(
                    "UPDATE queue_items SET position = ? WHERE id = ?",
                    (pos, item_id),
                )
            rows = conn.execute(
                "SELECT * FROM queue_items ORDER BY position ASC, id ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def move_queue_item(self, item_id: int, direction: str) -> list[dict[str, Any]]:
        items = self.list_queue(include_history=True)
        ids = [int(it["id"]) for it in items]
        if item_id not in ids:
            return items
        idx = ids.index(item_id)
        if direction == "up" and idx > 0:
            ids[idx - 1], ids[idx] = ids[idx], ids[idx - 1]
        elif direction == "down" and idx < len(ids) - 1:
            ids[idx + 1], ids[idx] = ids[idx], ids[idx + 1]
        elif direction == "top":
            ids.insert(0, ids.pop(idx))
        return self.reorder_queue(ids)

    def delete_queue_item(self, item_id: int) -> bool:
        with self.session() as conn:
            cur = conn.execute("DELETE FROM queue_items WHERE id = ?", (item_id,))
            self._normalize_queue_positions(conn)
            return cur.rowcount > 0

    def delete_queue_items_matching_path(
        self, file_path: str, video_id: str | None = None
    ) -> list[int]:
        """Delete queue items referencing a deleted cached file (returns deleted IDs)."""
        with self.session() as conn:
            if video_id:
                rows = conn.execute(
                    "SELECT id FROM queue_items "
                    "WHERE source = ? OR local_path = ? OR video_id = ?",
                    (file_path, file_path, video_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id FROM queue_items WHERE source = ? OR local_path = ?",
                    (file_path, file_path),
                ).fetchall()
            ids = [int(r["id"]) for r in rows]
            if ids:
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"DELETE FROM queue_items WHERE id IN ({placeholders})", ids
                )
                self._normalize_queue_positions(conn)
            return ids

    def clear_queue(self, scope: str = "all") -> int:
        """Clear queue items: 'all', 'completed' (played/failed/skipped), or 'pending'."""
        with self.session() as conn:
            if scope == "completed":
                cur = conn.execute(
                    "DELETE FROM queue_items WHERE status IN ('played', 'failed', 'skipped')"
                )
            elif scope == "pending":
                cur = conn.execute("DELETE FROM queue_items WHERE status = 'pending'")
            else:
                cur = conn.execute("DELETE FROM queue_items")
            self._normalize_queue_positions(conn)
            return cur.rowcount

    # ------------------------------------------------------------------
    # Saved Playlists
    # ------------------------------------------------------------------

    def list_playlists(self) -> list[dict[str, Any]]:
        with self.session() as conn:
            rows = conn.execute(
                """
                SELECT p.*, COUNT(pi.id) AS item_count
                FROM playlists p
                LEFT JOIN playlist_items pi ON pi.playlist_id = p.id
                GROUP BY p.id
                ORDER BY p.updated_at DESC, p.id DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def get_playlist(self, playlist_id: int) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM playlists WHERE id = ?", (playlist_id,)
            ).fetchone()
            if not row:
                return None
            items = conn.execute(
                "SELECT * FROM playlist_items WHERE playlist_id = ? "
                "ORDER BY position ASC, id ASC",
                (playlist_id,),
            ).fetchall()
            data = dict(row)
            data["items"] = [dict(it) for it in items]
            data["item_count"] = len(items)
            return data

    def create_playlist(self, name: str, description: str = "") -> dict[str, Any]:
        now = utc_now_iso()
        cleaned_name = name.strip()
        if not cleaned_name:
            raise ValueError("Playlist name cannot be empty.")
        with self.session() as conn:
            cur = conn.execute(
                "INSERT INTO playlists(name, description, created_at, updated_at) "
                "VALUES(?, ?, ?, ?)",
                (cleaned_name, description.strip(), now, now),
            )
            pid = int(cur.lastrowid)
        return self.get_playlist(pid) or {}

    def update_playlist(
        self, playlist_id: int, *, name: str | None = None, description: str | None = None
    ) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM playlists WHERE id = ?", (playlist_id,)
            ).fetchone()
            if not row:
                return None
            new_name = name.strip() if name is not None else row["name"]
            if not new_name:
                raise ValueError("Playlist name cannot be empty.")
            new_desc = (
                description.strip() if description is not None else row["description"]
            )
            conn.execute(
                "UPDATE playlists SET name = ?, description = ?, updated_at = ? WHERE id = ?",
                (new_name, new_desc, utc_now_iso(), playlist_id),
            )
        return self.get_playlist(playlist_id)

    def delete_playlist(self, playlist_id: int) -> bool:
        with self.session() as conn:
            cur = conn.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
            return cur.rowcount > 0

    def add_playlist_items(
        self, playlist_id: int, items: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.session() as conn:
            exists = conn.execute(
                "SELECT id FROM playlists WHERE id = ?", (playlist_id,)
            ).fetchone()
            if not exists:
                return None
            max_row = conn.execute(
                "SELECT COALESCE(MAX(position), 0) AS max_pos "
                "FROM playlist_items WHERE playlist_id = ?",
                (playlist_id,),
            ).fetchone()
            next_pos = int(max_row["max_pos"]) + 1
            for item in items:
                conn.execute(
                    """
                    INSERT INTO playlist_items(
                        playlist_id, position, source_type, source, title, uploader,
                        video_id, duration_seconds, added_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        playlist_id,
                        next_pos,
                        item["source_type"],
                        item["source"],
                        item.get("title") or item["source"],
                        item.get("uploader") or "",
                        item.get("video_id") or "",
                        item.get("duration_seconds"),
                        now,
                    ),
                )
                next_pos += 1
            conn.execute(
                "UPDATE playlists SET updated_at = ? WHERE id = ?", (now, playlist_id)
            )
        return self.get_playlist(playlist_id)

    def delete_playlist_item(self, playlist_id: int, item_id: int) -> dict[str, Any] | None:
        with self.session() as conn:
            conn.execute(
                "DELETE FROM playlist_items WHERE playlist_id = ? AND id = ?",
                (playlist_id, item_id),
            )
            rows = conn.execute(
                "SELECT id FROM playlist_items WHERE playlist_id = ? "
                "ORDER BY position ASC, id ASC",
                (playlist_id,),
            ).fetchall()
            for idx, r in enumerate(rows, start=1):
                conn.execute(
                    "UPDATE playlist_items SET position = ? WHERE id = ?",
                    (idx, r["id"]),
                )
            conn.execute(
                "UPDATE playlists SET updated_at = ? WHERE id = ?",
                (utc_now_iso(), playlist_id),
            )
        return self.get_playlist(playlist_id)

    def delete_playlist_items_matching_path(self, file_path: str) -> int:
        with self.session() as conn:
            cur = conn.execute(
                "DELETE FROM playlist_items WHERE source = ?", (file_path,)
            )
            return cur.rowcount

    def reorder_playlist_items(
        self, playlist_id: int, ordered_ids: list[int]
    ) -> dict[str, Any] | None:
        with self.session() as conn:
            existing = [
                int(r["id"])
                for r in conn.execute(
                    "SELECT id FROM playlist_items WHERE playlist_id = ? "
                    "ORDER BY position ASC, id ASC",
                    (playlist_id,),
                ).fetchall()
            ]
            seen: set[int] = set()
            final_order: list[int] = []
            for iid in ordered_ids:
                if iid in existing and iid not in seen:
                    final_order.append(iid)
                    seen.add(iid)
            for iid in existing:
                if iid not in seen:
                    final_order.append(iid)
            for pos, iid in enumerate(final_order, start=1):
                conn.execute(
                    "UPDATE playlist_items SET position = ? WHERE id = ?",
                    (pos, iid),
                )
            conn.execute(
                "UPDATE playlists SET updated_at = ? WHERE id = ?",
                (utc_now_iso(), playlist_id),
            )
        return self.get_playlist(playlist_id)

    # ------------------------------------------------------------------
    # Playback History
    # ------------------------------------------------------------------

    def add_history(
        self,
        category: str,
        title: str,
        *,
        source: str = "",
        status: str = "completed",
        details: str = "",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self.session() as conn:
            cur = conn.execute(
                "INSERT INTO playback_history(category, title, source, status, details, created_at) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                (category, title, source, status, details, now),
            )
            row = conn.execute(
                "SELECT * FROM playback_history WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return dict(row)

    def list_history(
        self, *, category: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        clamped = max(1, min(200, int(limit)))
        with self.session() as conn:
            if category:
                rows = conn.execute(
                    "SELECT * FROM playback_history WHERE category = ? "
                    "ORDER BY id DESC LIMIT ?",
                    (category, clamped),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM playback_history ORDER BY id DESC LIMIT ?",
                    (clamped,),
                ).fetchall()
            return [dict(r) for r in rows]

    def clear_history(self) -> int:
        with self.session() as conn:
            cur = conn.execute("DELETE FROM playback_history")
            return cur.rowcount

    # ------------------------------------------------------------------
    # Local Library Directories
    # ------------------------------------------------------------------

    def list_local_dirs(self) -> list[dict[str, Any]]:
        with self.session() as conn:
            rows = conn.execute(
                "SELECT * FROM local_library_dirs ORDER BY id ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def add_local_dir(self, label: str, path: str) -> dict[str, Any]:
        cleaned_label = label.strip() or Path(path).name or "Folder"
        resolved = str(Path(path).expanduser().resolve())
        now = utc_now_iso()
        with self.session() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO local_library_dirs(label, path, created_at) "
                "VALUES(?, ?, ?)",
                (cleaned_label, resolved, now),
            )
            row = conn.execute(
                "SELECT * FROM local_library_dirs WHERE path = ?", (resolved,)
            ).fetchone()
            return dict(row)

    def delete_local_dir(self, dir_id: int) -> bool:
        with self.session() as conn:
            cur = conn.execute("DELETE FROM local_library_dirs WHERE id = ?", (dir_id,))
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Alexa Control Presets (Smart Switches, Weather, Alarms, Routines)
    # ------------------------------------------------------------------

    def list_alexa_presets(self, *, category: str | None = None) -> list[dict[str, Any]]:
        with self.session() as conn:
            if category:
                rows = conn.execute(
                    "SELECT * FROM alexa_presets WHERE category = ? "
                    "ORDER BY position ASC, id ASC",
                    (category,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM alexa_presets ORDER BY position ASC, id ASC"
                ).fetchall()
            return [dict(r) for r in rows]

    def get_alexa_preset(self, preset_id: int) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM alexa_presets WHERE id = ?", (preset_id,)
            ).fetchone()
            return dict(row) if row else None

    def create_alexa_preset(
        self,
        *,
        name: str,
        category: str,
        command_text: str,
        off_command_text: str = "",
        icon: str = "⚡",
    ) -> dict[str, Any]:
        cleaned_name = name.strip()
        cleaned_cmd = command_text.strip()
        if not cleaned_name:
            raise ValueError("Preset name cannot be empty.")
        if not cleaned_cmd:
            raise ValueError("Command text cannot be empty.")
        now = utc_now_iso()
        with self.session() as conn:
            max_row = conn.execute(
                "SELECT COALESCE(MAX(position), 0) AS max_pos FROM alexa_presets"
            ).fetchone()
            next_pos = int(max_row["max_pos"]) + 1
            cur = conn.execute(
                """
                INSERT INTO alexa_presets(
                    name, category, command_text, off_command_text, icon, position, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cleaned_name,
                    category,
                    cleaned_cmd,
                    off_command_text.strip(),
                    (icon or "⚡").strip() or "⚡",
                    next_pos,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM alexa_presets WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return dict(row)

    def update_alexa_preset(
        self,
        preset_id: int,
        *,
        name: str | None = None,
        category: str | None = None,
        command_text: str | None = None,
        off_command_text: str | None = None,
        icon: str | None = None,
    ) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM alexa_presets WHERE id = ?", (preset_id,)
            ).fetchone()
            if not row:
                return None
            new_name = name.strip() if name is not None else row["name"]
            new_cmd = command_text.strip() if command_text is not None else row["command_text"]
            if not new_name:
                raise ValueError("Preset name cannot be empty.")
            if not new_cmd:
                raise ValueError("Command text cannot be empty.")
            new_cat = category if category is not None else row["category"]
            new_off = (
                off_command_text.strip()
                if off_command_text is not None
                else row["off_command_text"]
            )
            new_icon = (icon.strip() or "⚡") if icon is not None else row["icon"]
            conn.execute(
                """
                UPDATE alexa_presets
                SET name = ?, category = ?, command_text = ?, off_command_text = ?, icon = ?
                WHERE id = ?
                """,
                (new_name, new_cat, new_cmd, new_off, new_icon, preset_id),
            )
            updated = conn.execute(
                "SELECT * FROM alexa_presets WHERE id = ?", (preset_id,)
            ).fetchone()
            return dict(updated) if updated else None

    def delete_alexa_preset(self, preset_id: int) -> bool:
        with self.session() as conn:
            cur = conn.execute("DELETE FROM alexa_presets WHERE id = ?", (preset_id,))
            return cur.rowcount > 0

    def reset_default_alexa_presets(self) -> list[dict[str, Any]]:
        now = utc_now_iso()
        with self.session() as conn:
            conn.execute("DELETE FROM alexa_presets")
            for pos, p in enumerate(DEFAULT_ALEXA_PRESETS, start=1):
                conn.execute(
                    """
                    INSERT INTO alexa_presets(
                        name, category, command_text, off_command_text, icon, position, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        p["name"],
                        p["category"],
                        p["command_text"],
                        p.get("off_command_text", ""),
                        p.get("icon", "⚡"),
                        pos,
                        now,
                    ),
                )
        return self.list_alexa_presets()

    # ------------------------------------------------------------------
    # Scheduled Notification Alarms (Background Scheduler)
    # ------------------------------------------------------------------

    def list_scheduled_alarms(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        with self.session() as conn:
            if enabled_only:
                rows = conn.execute(
                    "SELECT * FROM scheduled_alarms WHERE enabled = 1 "
                    "ORDER BY time_hm ASC, id ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM scheduled_alarms ORDER BY time_hm ASC, id ASC"
                ).fetchall()
            return [dict(r) for r in rows]

    def get_scheduled_alarm(self, alarm_id: int) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM scheduled_alarms WHERE id = ?", (alarm_id,)
            ).fetchone()
            return dict(row) if row else None

    def create_scheduled_alarm(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name", "")).strip()
        time_hm = str(payload.get("time_hm", "")).strip()
        if not name:
            raise ValueError("Alarm name cannot be empty.")
        if not time_hm:
            raise ValueError("Alarm time (HH:MM) is required.")
        now = utc_now_iso()
        with self.session() as conn:
            cur = conn.execute(
                """
                INSERT INTO scheduled_alarms(
                    name, time_hm, recurrence, days_of_week, enabled,
                    notification_message, notify_mode, chimes_before, chimes_after,
                    chime_sound, volume_level, alexa_command, audio_source,
                    last_triggered_key, last_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?)
                """,
                (
                    name,
                    time_hm,
                    str(payload.get("recurrence", "daily") or "daily"),
                    str(payload.get("days_of_week", "") or "").strip(),
                    1 if payload.get("enabled", True) else 0,
                    str(payload.get("notification_message", "") or "").strip(),
                    str(payload.get("notify_mode", "speak") or "speak"),
                    max(0, int(payload.get("chimes_before", 1) or 0)),
                    max(0, int(payload.get("chimes_after", 0) or 0)),
                    str(payload.get("chime_sound", "") or "").strip(),
                    payload.get("volume_level"),
                    str(payload.get("alexa_command", "") or "").strip(),
                    str(payload.get("audio_source", "") or "").strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM scheduled_alarms WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return dict(row)

    def update_scheduled_alarm(
        self, alarm_id: int, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM scheduled_alarms WHERE id = ?", (alarm_id,)
            ).fetchone()
            if not row:
                return None
            existing = dict(row)
            merged = dict(existing)
            for key in (
                "name",
                "time_hm",
                "recurrence",
                "days_of_week",
                "notification_message",
                "notify_mode",
                "chime_sound",
                "alexa_command",
                "audio_source",
            ):
                if key in updates and updates[key] is not None:
                    merged[key] = str(updates[key]).strip()
            if "enabled" in updates and updates["enabled"] is not None:
                merged["enabled"] = 1 if updates["enabled"] else 0
            if "chimes_before" in updates and updates["chimes_before"] is not None:
                merged["chimes_before"] = max(0, int(updates["chimes_before"]))
            if "chimes_after" in updates and updates["chimes_after"] is not None:
                merged["chimes_after"] = max(0, int(updates["chimes_after"]))
            if updates.get("clear_volume_level"):
                merged["volume_level"] = None
            elif "volume_level" in updates and updates["volume_level"] is not None:
                merged["volume_level"] = float(updates["volume_level"])

            if not merged["name"]:
                raise ValueError("Alarm name cannot be empty.")
            if not merged["time_hm"]:
                raise ValueError("Alarm time (HH:MM) is required.")

            # Reset last_triggered_key if time changed so updated alarm can fire today
            last_key = (
                ""
                if merged["time_hm"] != existing["time_hm"]
                else existing["last_triggered_key"]
            )
            conn.execute(
                """
                UPDATE scheduled_alarms
                SET name = ?, time_hm = ?, recurrence = ?, days_of_week = ?,
                    enabled = ?, notification_message = ?, notify_mode = ?,
                    chimes_before = ?, chimes_after = ?, chime_sound = ?,
                    volume_level = ?, alexa_command = ?, audio_source = ?,
                    last_triggered_key = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    merged["name"],
                    merged["time_hm"],
                    merged["recurrence"],
                    merged["days_of_week"],
                    merged["enabled"],
                    merged["notification_message"],
                    merged["notify_mode"],
                    merged["chimes_before"],
                    merged["chimes_after"],
                    merged["chime_sound"],
                    merged["volume_level"],
                    merged["alexa_command"],
                    merged["audio_source"],
                    last_key,
                    utc_now_iso(),
                    alarm_id,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM scheduled_alarms WHERE id = ?", (alarm_id,)
            ).fetchone()
            return dict(updated) if updated else None

    def mark_alarm_triggered(
        self,
        alarm_id: int,
        *,
        trigger_key: str | None = None,
        status: str = "completed",
        disable_if_once: bool = False,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM scheduled_alarms WHERE id = ?", (alarm_id,)
            ).fetchone()
            if not row:
                return None
            new_enabled = (
                0
                if (disable_if_once and row["recurrence"] == "once")
                else row["enabled"]
            )
            new_key = trigger_key if trigger_key is not None else row["last_triggered_key"]
            conn.execute(
                """
                UPDATE scheduled_alarms
                SET enabled = ?, last_triggered_key = ?, last_triggered_at = ?,
                    last_status = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_enabled, new_key, now, status, now, alarm_id),
            )
            updated = conn.execute(
                "SELECT * FROM scheduled_alarms WHERE id = ?", (alarm_id,)
            ).fetchone()
            return dict(updated) if updated else None

    def delete_scheduled_alarm(self, alarm_id: int) -> bool:
        with self.session() as conn:
            cur = conn.execute(
                "DELETE FROM scheduled_alarms WHERE id = ?", (alarm_id,)
            )
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Media Tags (YouTube, Cached Music, Playlists, Local Audio)
    # ------------------------------------------------------------------

    def list_tags(
        self,
        *,
        source_type: str | None = None,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        q_norm = normalize_tag_name(query or "").lower()
        with self.session() as conn:
            if source_type:
                rows = conn.execute(
                    """
                    SELECT t.id, t.name, t.color, t.created_at,
                           COUNT(mi.media_key) AS item_count
                    FROM tags t
                    LEFT JOIN media_item_tags mit ON mit.tag_id = t.id
                    LEFT JOIN media_items mi
                        ON mi.media_key = mit.media_key AND mi.source_type = ?
                    GROUP BY t.id
                    ORDER BY t.name COLLATE NOCASE ASC
                    """,
                    (source_type,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT t.id, t.name, t.color, t.created_at,
                           COUNT(mit.media_key) AS item_count
                    FROM tags t
                    LEFT JOIN media_item_tags mit ON mit.tag_id = t.id
                    GROUP BY t.id
                    ORDER BY t.name COLLATE NOCASE ASC
                    """
                ).fetchall()
            result = [dict(r) for r in rows]
            if q_norm:
                result = [r for r in result if q_norm in r["name"].lower()]
            return result

    def get_tag(self, tag_id: int) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                """
                SELECT t.id, t.name, t.color, t.created_at,
                       COUNT(mit.media_key) AS item_count
                FROM tags t
                LEFT JOIN media_item_tags mit ON mit.tag_id = t.id
                WHERE t.id = ?
                GROUP BY t.id
                """,
                (tag_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_tag_by_name(self, name: str) -> dict[str, Any] | None:
        cleaned = normalize_tag_name(name)
        if not cleaned:
            return None
        with self.session() as conn:
            row = conn.execute(
                """
                SELECT t.id, t.name, t.color, t.created_at,
                       COUNT(mit.media_key) AS item_count
                FROM tags t
                LEFT JOIN media_item_tags mit ON mit.tag_id = t.id
                WHERE t.name = ? COLLATE NOCASE
                GROUP BY t.id
                """,
                (cleaned,),
            ).fetchone()
            return dict(row) if row else None

    def create_tag(self, name: str, color: str = "") -> dict[str, Any]:
        cleaned = normalize_tag_name(name)
        if not cleaned:
            raise ValueError("Tag name cannot be empty.")
        cleaned = cleaned[:60]
        now = utc_now_iso()
        with self.session() as conn:
            cur = conn.execute(
                "INSERT INTO tags(name, color, created_at) VALUES(?, ?, ?)",
                (cleaned, str(color or "").strip()[:32], now),
            )
            tag_id = int(cur.lastrowid)
        return self.get_tag(tag_id) or {}

    def _get_or_create_tag_conn(
        self, conn: sqlite3.Connection, name: str, color: str = ""
    ) -> dict[str, Any]:
        cleaned = normalize_tag_name(name)[:60]
        if not cleaned:
            raise ValueError("Tag name cannot be empty.")
        row = conn.execute(
            "SELECT id, name, color, created_at FROM tags WHERE name = ? COLLATE NOCASE",
            (cleaned,),
        ).fetchone()
        if row:
            return dict(row)
        now = utc_now_iso()
        cur = conn.execute(
            "INSERT INTO tags(name, color, created_at) VALUES(?, ?, ?)",
            (cleaned, str(color or "").strip()[:32], now),
        )
        new_row = conn.execute(
            "SELECT id, name, color, created_at FROM tags WHERE id = ?",
            (int(cur.lastrowid),),
        ).fetchone()
        return dict(new_row)

    def update_tag(
        self,
        tag_id: int,
        *,
        name: str | None = None,
        color: str | None = None,
    ) -> dict[str, Any] | None:
        with self.session() as conn:
            row = conn.execute(
                "SELECT * FROM tags WHERE id = ?", (tag_id,)
            ).fetchone()
            if not row:
                return None
            new_name = (
                normalize_tag_name(name)[:60]
                if name is not None
                else row["name"]
            )
            if not new_name:
                raise ValueError("Tag name cannot be empty.")
            new_color = (
                str(color).strip()[:32]
                if color is not None
                else row["color"]
            )
            conn.execute(
                "UPDATE tags SET name = ?, color = ? WHERE id = ?",
                (new_name, new_color, tag_id),
            )
        return self.get_tag(tag_id)

    def delete_tag(self, tag_id: int) -> bool:
        with self.session() as conn:
            cur = conn.execute("DELETE FROM tags WHERE id = ?", (tag_id,))
            if cur.rowcount > 0:
                # Remove media_items that no longer have any tags attached
                conn.execute(
                    """
                    DELETE FROM media_items
                    WHERE media_key NOT IN (SELECT DISTINCT media_key FROM media_item_tags)
                    """
                )
            return cur.rowcount > 0

    def _get_tags_for_keys_conn(
        self, conn: sqlite3.Connection, media_keys: list[str]
    ) -> dict[str, list[dict[str, Any]]]:
        unique_keys = [k for k in dict.fromkeys(media_keys) if k]
        if not unique_keys:
            return {}
        placeholders = ",".join("?" for _ in unique_keys)
        rows = conn.execute(
            f"""
            SELECT mit.media_key, t.id, t.name, t.color
            FROM media_item_tags mit
            JOIN tags t ON t.id = mit.tag_id
            WHERE mit.media_key IN ({placeholders})
            ORDER BY t.name COLLATE NOCASE ASC
            """,
            unique_keys,
        ).fetchall()
        grouped: dict[str, list[dict[str, Any]]] = {k: [] for k in unique_keys}
        for r in rows:
            grouped[r["media_key"]].append(
                {"id": int(r["id"]), "name": r["name"], "color": r["color"]}
            )
        return grouped

    def get_tags_for_media_keys(
        self, media_keys: list[str]
    ) -> dict[str, list[dict[str, Any]]]:
        with self.session() as conn:
            return self._get_tags_for_keys_conn(conn, media_keys)

    def enrich_media_items(
        self,
        items: list[dict[str, Any]],
        *,
        default_source_type: str = "",
    ) -> list[dict[str, Any]]:
        """Attach canonical ``media_key`` and ``tags`` list to media dicts in-place."""
        keys: list[str] = []
        for it in items:
            st = str(it.get("source_type") or default_source_type or "").strip().lower()
            src = str(it.get("source") or it.get("path") or "").strip()
            lp = str(it.get("local_path") or it.get("path") or "").strip()
            vid = str(it.get("video_id") or "").strip()
            key = str(it.get("media_key") or "").strip()
            if not key and st and (src or lp or vid):
                try:
                    key = canonical_media_key(st, src, local_path=lp, video_id=vid)
                except ValueError:
                    key = ""
            it["media_key"] = key
            if key:
                keys.append(key)

        tag_map = self.get_tags_for_media_keys(keys) if keys else {}
        for it in items:
            it["tags"] = tag_map.get(it.get("media_key", ""), [])
        return items

    def assign_tags_to_media(
        self,
        *,
        source_type: str,
        source: str,
        tags: list[str],
        title: str = "",
        uploader: str = "",
        video_id: str = "",
        local_path: str = "",
        duration_seconds: float | None = None,
        media_key: str | None = None,
    ) -> dict[str, Any]:
        cleaned_tags = parse_tag_list(tags)
        if not cleaned_tags:
            raise ValueError("Provide at least one non-empty tag name.")

        st = str(source_type or "").strip().lower()
        if st not in {"youtube", "cached", "local"}:
            raise ValueError(f"Unsupported source_type for tagging: {source_type}")

        vid = str(video_id or "").strip()
        if not vid and st == "youtube":
            vid = yt_mod.extract_youtube_video_id(source) or ""

        key = (media_key or "").strip() or canonical_media_key(
            st, source, local_path=local_path, video_id=vid
        )
        now = utc_now_iso()
        resolved_local_path = str(local_path or "").strip()
        if st in {"local", "cached"} and not resolved_local_path and source:
            resolved_local_path = str(source)

        with self.session() as conn:
            existing = conn.execute(
                "SELECT * FROM media_items WHERE media_key = ?", (key,)
            ).fetchone()
            if existing:
                # Preserve richer existing metadata; upgrade 'youtube' -> 'cached' if cached locally
                eff_st = (
                    "cached"
                    if (existing["source_type"] == "cached" or st == "cached")
                    and key.startswith("yt:")
                    else st
                )
                eff_source = (
                    resolved_local_path
                    if eff_st == "cached" and resolved_local_path
                    else (source or existing["source"])
                )
                eff_title = (title or "").strip() or existing["title"] or eff_source
                eff_uploader = (uploader or "").strip() or existing["uploader"]
                eff_vid = vid or existing["video_id"]
                eff_lp = resolved_local_path or existing["local_path"]
                eff_dur = (
                    duration_seconds
                    if duration_seconds is not None
                    else existing["duration_seconds"]
                )
                conn.execute(
                    """
                    UPDATE media_items
                    SET source_type = ?, source = ?, title = ?, uploader = ?,
                        video_id = ?, local_path = ?, duration_seconds = ?, updated_at = ?
                    WHERE media_key = ?
                    """,
                    (
                        eff_st,
                        eff_source,
                        eff_title,
                        eff_uploader,
                        eff_vid,
                        eff_lp,
                        eff_dur,
                        now,
                        key,
                    ),
                )
            else:
                eff_title = (title or "").strip() or Path(source).stem or source
                conn.execute(
                    """
                    INSERT INTO media_items(
                        media_key, source_type, source, title, uploader, video_id,
                        local_path, duration_seconds, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        key,
                        st,
                        source,
                        eff_title,
                        (uploader or "").strip(),
                        vid,
                        resolved_local_path,
                        duration_seconds,
                        now,
                    ),
                )

            for tname in cleaned_tags:
                tag_row = self._get_or_create_tag_conn(conn, tname)
                conn.execute(
                    "INSERT OR IGNORE INTO media_item_tags(media_key, tag_id, created_at) "
                    "VALUES(?, ?, ?)",
                    (key, int(tag_row["id"]), now),
                )

            item_row = conn.execute(
                "SELECT * FROM media_items WHERE media_key = ?", (key,)
            ).fetchone()
            tag_map = self._get_tags_for_keys_conn(conn, [key])
            item_dict = dict(item_row) if item_row else {"media_key": key}
            item_dict["tags"] = tag_map.get(key, [])
            return {
                "media_key": key,
                "item": item_dict,
                "tags": item_dict["tags"],
            }

    def remove_tag_from_media(
        self,
        media_key: str,
        *,
        tag_id: int | None = None,
        tag_name: str | None = None,
    ) -> dict[str, Any]:
        key = str(media_key or "").strip()
        if not key:
            raise ValueError("media_key is required.")
        with self.session() as conn:
            resolved_tag_id = tag_id
            if resolved_tag_id is None and tag_name:
                trow = conn.execute(
                    "SELECT id FROM tags WHERE name = ? COLLATE NOCASE",
                    (normalize_tag_name(tag_name),),
                ).fetchone()
                resolved_tag_id = int(trow["id"]) if trow else None

            removed = False
            if resolved_tag_id is not None:
                cur = conn.execute(
                    "DELETE FROM media_item_tags WHERE media_key = ? AND tag_id = ?",
                    (key, resolved_tag_id),
                )
                removed = cur.rowcount > 0

            remaining_map = self._get_tags_for_keys_conn(conn, [key])
            remaining = remaining_map.get(key, [])
            if not remaining:
                conn.execute("DELETE FROM media_items WHERE media_key = ?", (key,))
            return {
                "removed": removed,
                "media_key": key,
                "tags": remaining,
            }

    def delete_media_item_by_path(self, file_path: str) -> bool:
        try:
            key = f"file:{Path(file_path).expanduser().resolve()}"
        except OSError:
            key = f"file:{file_path}"
        with self.session() as conn:
            cur = conn.execute("DELETE FROM media_items WHERE media_key = ?", (key,))
            return cur.rowcount > 0

    def list_tagged_media(
        self,
        *,
        tag_names: list[str] | None = None,
        tag_id: int | None = None,
        match: str = "any",
        source_type: str | None = None,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        cleaned_names = parse_tag_list(tag_names)
        q_norm = normalize_tag_name(query or "").lower()
        match_mode = "all" if str(match or "").lower() == "all" else "any"

        with self.session() as conn:
            where_clauses: list[str] = []
            params: list[Any] = []

            if source_type and source_type in {"youtube", "cached", "local"}:
                where_clauses.append("mi.source_type = ?")
                params.append(source_type)

            if tag_id is not None:
                where_clauses.append(
                    "EXISTS (SELECT 1 FROM media_item_tags mit "
                    "WHERE mit.media_key = mi.media_key AND mit.tag_id = ?)"
                )
                params.append(int(tag_id))

            if cleaned_names:
                lower_names = [n.lower() for n in cleaned_names]
                placeholders = ",".join("?" for _ in lower_names)
                if match_mode == "all":
                    where_clauses.append(
                        f"(SELECT COUNT(DISTINCT LOWER(t.name)) "
                        f"FROM media_item_tags mit "
                        f"JOIN tags t ON t.id = mit.tag_id "
                        f"WHERE mit.media_key = mi.media_key "
                        f"AND LOWER(t.name) IN ({placeholders})) = ?"
                    )
                    params.extend(lower_names)
                    params.append(len(lower_names))
                else:
                    where_clauses.append(
                        f"EXISTS (SELECT 1 FROM media_item_tags mit "
                        f"JOIN tags t ON t.id = mit.tag_id "
                        f"WHERE mit.media_key = mi.media_key "
                        f"AND LOWER(t.name) IN ({placeholders}))"
                    )
                    params.extend(lower_names)

            where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
            rows = conn.execute(
                f"""
                SELECT mi.*
                FROM media_items mi
                {where_sql}
                ORDER BY mi.updated_at DESC, mi.title COLLATE NOCASE ASC
                """,
                params,
            ).fetchall()

            items = [dict(r) for r in rows]
            if not items:
                return []

            tag_map = self._get_tags_for_keys_conn(
                conn, [it["media_key"] for it in items]
            )
            enriched: list[dict[str, Any]] = []
            for it in items:
                it["tags"] = tag_map.get(it["media_key"], [])
                if q_norm:
                    haystack = " ".join(
                        [
                            it.get("title", ""),
                            it.get("uploader", ""),
                            it.get("source", ""),
                            it.get("video_id", ""),
                            " ".join(t["name"] for t in it["tags"]),
                        ]
                    ).lower()
                    if q_norm not in haystack:
                        continue
                enriched.append(it)
            return enriched
