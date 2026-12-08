"""Background audio playback & queue orchestration worker.

Runs a single daemon thread inside the FastAPI process to execute queued
YouTube, cached MP3, and local audio items sequentially via ``echo_player.play_audio_file``.

Key behaviors:
  - Supports Play, Stop, Skip Next, Play Specific Item, Play Now, Reorder, and Delete-while-playing.
  - Honors SQLite ``ui_settings`` for ``repeat_mode`` ('off' | 'all' | 'one'),
    ``shuffle``, and ``keep_connected_between_tracks``.
  - Keeps Bluetooth connected across consecutive queued tracks and disconnects
    cleanly when the queue finishes or is stopped (if configured in ``config.json``).
  - Also stops any external CLI background audio process (``data/echo-audio.pid``) on Stop.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator

from vaani.core import audio_backend as audio_mod
from vaani.core import home_assistant as ha_mod
from vaani.db import Database
from vaani.services.config_service import ConfigService

LOG = logging.getLogger(__name__)


class QueueWorker:
    """Thread-safe audio playback queue controller."""

    def __init__(
        self,
        db: Database,
        config_service: ConfigService,
        data_dir: Path,
        *,
        play_fn: Callable[..., dict[str, Any]] | None = None,
        auto_start: bool = True,
    ) -> None:
        self.db = db
        self.config_service = config_service
        self.data_dir = Path(data_dir).resolve()
        self.play_fn = play_fn or ha_mod.play_audio_file

        self._state_lock = threading.RLock()
        self._wakeup = threading.Event()
        self._shutdown = threading.Event()

        self._playback_enabled = False
        self._active_item_id: int | None = None
        self._active_item_snapshot: dict[str, Any] | None = None
        self._active_stop_event: threading.Event | None = None
        self._active_pause_event: threading.Event | None = None
        self._user_paused = False
        self._announcement_holds = 0
        self._announcement_reason = ""
        self._interrupt_reason: str | None = None  # 'stop' | 'skip' | 'delete' | 'replace'
        self._last_error: str = ""
        self._bt_session_opened = False

        self._thread: threading.Thread | None = None
        if auto_start:
            self.start_thread()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start_thread(self) -> None:
        with self._state_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._shutdown.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="vaani-queue-worker",
                daemon=True,
            )
            self._thread.start()

    def shutdown(self) -> None:
        self.stop(disconnect_bt=False)
        self._shutdown.set()
        self._wakeup.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    # ------------------------------------------------------------------
    # Public Control Operations
    # ------------------------------------------------------------------

    def _sync_pause_event_locked(self) -> None:
        if self._active_pause_event is None:
            return
        if self._user_paused or self._announcement_holds > 0:
            self._active_pause_event.set()
        else:
            self._active_pause_event.clear()

    @contextlib.contextmanager
    def pause_for_announcement(
        self,
        reason: str = "announcement",
        *,
        settle_seconds: float = 0.35,
        resume_delay_seconds: float = 0.8,
        sleep_fn: Callable[[float], Any] | None = None,
    ) -> Iterator[bool]:
        """Temporarily pause YouTube/local playback while news/reminders/announcements play.

        Yields ``True`` if a track was actively playing (not already manually paused),
        so callers know to wait for Echo TTS/chimes to complete before exiting the block.
        Nested/overlapping announcements are reference-counted, and manual user pause
        is always preserved when the announcement finishes.
        """
        if sleep_fn is None:
            sleep_fn = time.sleep

        with self._state_lock:
            was_actively_playing = bool(
                self._active_item_id is not None
                and self._active_pause_event is not None
                and not self._user_paused
            )
            self._announcement_holds += 1
            if reason:
                self._announcement_reason = str(reason)
            self._sync_pause_event_locked()

        if was_actively_playing and settle_seconds > 0:
            LOG.info("Paused active audio playback for %s.", reason)
            sleep_fn(settle_seconds)

        try:
            yield was_actively_playing
        finally:
            if was_actively_playing and resume_delay_seconds > 0:
                sleep_fn(resume_delay_seconds)
            resumed = False
            with self._state_lock:
                self._announcement_holds = max(0, self._announcement_holds - 1)
                if self._announcement_holds == 0:
                    self._announcement_reason = ""
                    if (
                        self._active_item_id is not None
                        and self._active_pause_event is not None
                        and not self._user_paused
                    ):
                        resumed = True
                self._sync_pause_event_locked()
                if self._announcement_holds == 0 and self._playback_enabled:
                    self._wakeup.set()
            if resumed:
                LOG.info("Resumed audio playback after %s.", reason)

    def get_state(self) -> dict[str, Any]:
        with self._state_lock:
            active_item = (
                dict(self._active_item_snapshot)
                if self._active_item_snapshot is not None
                else None
            )
            ui_settings = self.db.get_ui_settings()
            queue = self.db.list_queue(include_history=True)
            pending_count = sum(1 for it in queue if it["status"] == "pending")
            paused_for_ann = self._announcement_holds > 0
            is_paused = bool(
                active_item is not None
                and self._active_pause_event is not None
                and self._active_pause_event.is_set()
            )
            return {
                "is_playing": active_item is not None,
                "is_paused": is_paused,
                "user_paused": self._user_paused,
                "paused_for_announcement": paused_for_ann,
                "pause_reason": self._announcement_reason if paused_for_ann else "",
                "worker_active": active_item is not None,
                "playback_enabled": self._playback_enabled,
                "current_item": active_item,
                "pending_count": pending_count,
                "total_count": len(queue),
                "last_error": self._last_error,
                "repeat_mode": ui_settings.get("repeat_mode", "off"),
                "shuffle": bool(ui_settings.get("shuffle", False)),
                "keep_connected_between_tracks": bool(
                    ui_settings.get("keep_connected_between_tracks", True)
                ),
                "auto_play_on_enqueue": bool(
                    ui_settings.get("auto_play_on_enqueue", False)
                ),
            }

    def start_playback(self, *, replay_if_empty: bool = True) -> dict[str, Any]:
        with self._state_lock:
            self._last_error = ""
            if self._user_paused:
                self._user_paused = False
                self._sync_pause_event_locked()
                return self.get_state()
            if replay_if_empty and self.db.get_next_pending_item() is None:
                if self._active_item_id is None:
                    self.db.reset_played_to_pending()
            self._playback_enabled = True
            self._wakeup.set()
        return self.get_state()

    def pause(self) -> dict[str, Any]:
        with self._state_lock:
            if self._active_pause_event is not None:
                self._user_paused = True
                self._sync_pause_event_locked()
        return self.get_state()

    def resume(self) -> dict[str, Any]:
        with self._state_lock:
            self._user_paused = False
            self._sync_pause_event_locked()
        return self.get_state()

    def toggle_pause(self) -> dict[str, Any]:
        with self._state_lock:
            if self._active_pause_event is not None:
                self._user_paused = not self._user_paused
                self._sync_pause_event_locked()
        return self.get_state()

    def stop(self, *, disconnect_bt: bool = True) -> dict[str, Any]:
        with self._state_lock:
            self._playback_enabled = False
            self._user_paused = False
            self._interrupt_reason = "stop"
            if self._active_pause_event is not None:
                self._active_pause_event.clear()
            if self._active_stop_event is not None:
                self._active_stop_event.set()
            self._wakeup.set()

        if disconnect_bt and self._active_item_id is None:
            self._disconnect_bt_if_needed()

        return self.get_state()

    def skip_next(self) -> dict[str, Any]:
        with self._state_lock:
            self._playback_enabled = True
            self._user_paused = False
            if self._active_pause_event is not None:
                self._active_pause_event.clear()
            if self._active_stop_event is not None:
                self._interrupt_reason = "skip"
                self._active_stop_event.set()
            self._wakeup.set()
        return self.get_state()

    def play_now(
        self,
        items: list[dict[str, Any]],
        *,
        replace_queue: bool = False,
    ) -> list[dict[str, Any]]:
        with self._state_lock:
            self._last_error = ""
            self._user_paused = False
            if self._active_pause_event is not None:
                self._active_pause_event.clear()
            if replace_queue and self._active_stop_event is not None:
                self._interrupt_reason = "replace"
                self._active_stop_event.set()
            inserted = self.db.enqueue_items(
                items,
                play_next=not replace_queue,
                replace_queue=replace_queue,
            )
            if not replace_queue and self._active_stop_event is not None:
                self._interrupt_reason = "replace"
                self._active_stop_event.set()
            self._playback_enabled = True
            self._wakeup.set()
            return inserted

    def play_queue_item(self, item_id: int) -> dict[str, Any] | None:
        with self._state_lock:
            if self._active_item_id == item_id:
                self._user_paused = False
                self._sync_pause_event_locked()
                return self.db.get_queue_item(item_id)
            item = self.db.requeue_item(item_id, move_to_front=True)
            if item is None:
                return None
            self._last_error = ""
            self._user_paused = False
            if self._active_pause_event is not None:
                self._active_pause_event.clear()
            if self._active_stop_event is not None and self._active_item_id != item_id:
                self._interrupt_reason = "replace"
                self._active_stop_event.set()
            self._playback_enabled = True
            self._wakeup.set()
            return item

    def remove_queue_item(self, item_id: int) -> bool:
        with self._state_lock:
            if self._active_item_id == item_id and self._active_stop_event is not None:
                self._interrupt_reason = "delete"
                self._active_stop_event.set()
            return self.db.delete_queue_item(item_id)

    def clear_queue(self, scope: str = "all") -> int:
        with self._state_lock:
            if scope == "all" and self._active_stop_event is not None:
                self._playback_enabled = False
                self._interrupt_reason = "stop"
                self._active_stop_event.set()
            return self.db.clear_queue(scope=scope)

    def notify_paths_deleted(
        self, paths: set[str], video_ids: set[str] | None = None
    ) -> None:
        """Stop active playback immediately if the playing track's cache file was deleted."""
        vids = video_ids or set()
        with self._state_lock:
            snap = self._active_item_snapshot
            if snap is None:
                return
            match = (
                snap.get("source") in paths
                or snap.get("local_path") in paths
                or (snap.get("video_id") and snap.get("video_id") in vids)
            )
            if match and self._active_stop_event is not None:
                self._interrupt_reason = "delete"
                self._active_stop_event.set()

    # ------------------------------------------------------------------
    # Worker Loop
    # ------------------------------------------------------------------

    def _has_more_after(self, current_item_id: int, repeat_mode: str) -> bool:
        if repeat_mode in {"one", "all"}:
            return True
        queue = self.db.list_queue(include_history=False)
        return any(
            it["id"] != current_item_id and it["status"] == "pending" for it in queue
        )

    def _disconnect_bt_if_needed(self) -> None:
        try:
            cfg = self.config_service.load()
            bt_cfg = (cfg.get("audio", {}) or {}).get("bluetooth", {}) or {}
            if not bt_cfg.get("disconnect_after", True):
                return
            backend = audio_mod.create_audio_backend(cfg)
            if isinstance(backend, audio_mod.BluetoothAudioBackend):
                if backend.is_connected():
                    backend.disconnect()
        except Exception as exc:  # noqa: BLE001
            LOG.debug("Skipping post-queue Bluetooth disconnect: %s", exc)

    def _run_loop(self) -> None:
        while not self._shutdown.is_set():
            self._wakeup.wait(timeout=0.5)
            self._wakeup.clear()

            if self._shutdown.is_set():
                break

            with self._state_lock:
                enabled = self._playback_enabled
                held = self._announcement_holds > 0
            if not enabled or held:
                continue

            ui_settings = self.db.get_ui_settings()
            shuffle = bool(ui_settings.get("shuffle", False))
            repeat_mode = str(ui_settings.get("repeat_mode", "off"))

            item = self.db.get_next_pending_item(shuffle=shuffle)
            if item is None:
                if repeat_mode == "all":
                    reset_count = self.db.reset_played_to_pending()
                    if reset_count > 0:
                        item = self.db.get_next_pending_item(shuffle=shuffle)

            if item is None:
                with self._state_lock:
                    self._playback_enabled = False
                    should_disc = self._bt_session_opened
                    self._bt_session_opened = False
                if should_disc:
                    self._disconnect_bt_if_needed()
                continue

            self._execute_item(item, ui_settings)

    def _execute_item(self, item: dict[str, Any], ui_settings: dict[str, Any]) -> None:
        item_id = int(item["id"])
        stop_event = threading.Event()
        pause_event = threading.Event()
        with self._state_lock:
            self._active_item_id = item_id
            self._active_item_snapshot = dict(item)
            self._active_stop_event = stop_event
            self._active_pause_event = pause_event
            self._user_paused = False
            self._sync_pause_event_locked()
            self._interrupt_reason = None
            self._last_error = ""

        self.db.update_queue_item_status(item_id, "playing")
        repeat_mode = str(ui_settings.get("repeat_mode", "off"))
        keep_bt_between = bool(ui_settings.get("keep_connected_between_tracks", True))
        more_coming = self._has_more_after(item_id, repeat_mode)
        disconnect_after: bool | None = False if (keep_bt_between and more_coming) else None

        source_arg = item["local_path"] or item["source"]
        if item["source_type"] == "youtube" and item["local_path"]:
            if not Path(item["local_path"]).exists():
                source_arg = item["source"]

        try:
            res = self.play_fn(
                config_path=self.config_service.config_path,
                audio_file=source_arg,
                dry_run=False,
                disconnect_after=disconnect_after,
                volume_level=item.get("volume_level"),
                sink_volume_percent=item.get("sink_volume_percent"),
                chimes_before=int(item.get("chimes_before", 0) or 0),
                chimes_after=int(item.get("chimes_after", 0) or 0),
                allow_playlist=False,
                keep_cache=bool(item.get("keep_cache", 1)),
                stop_event_fn=stop_event.is_set,
                pause_event_fn=pause_event.is_set,
            )
            self._bt_session_opened = not bool(res.get("disconnected_after", False))

            with self._state_lock:
                reason = self._interrupt_reason

            played_tracks = res.get("played_tracks") or []
            resolved_path = item.get("local_path") or ""
            resolved_title = item.get("title")
            resolved_uploader = item.get("uploader") or ""
            resolved_dur = item.get("duration_seconds")
            if played_tracks:
                tr0 = played_tracks[0]
                resolved_path = tr0.get("path") or resolved_path
                resolved_title = tr0.get("title") or resolved_title
                resolved_uploader = tr0.get("uploader") or resolved_uploader
                resolved_dur = tr0.get("duration_seconds") or resolved_dur
            elif res.get("duration_seconds") is not None:
                resolved_dur = res.get("duration_seconds")

            if reason == "delete":
                # Already deleted from queue_items; just log history
                self.db.add_history(
                    item["source_type"],
                    resolved_title or item["source"],
                    source=item["source"],
                    status="removed",
                    details="Removed during playback",
                )
            elif reason in {"stop", "skip", "replace"} or res.get("stopped_early"):
                new_status = "pending" if reason == "stop" else "skipped"
                self.db.update_queue_item_status(
                    item_id,
                    new_status,
                    local_path=resolved_path,
                    title=resolved_title,
                    uploader=resolved_uploader,
                    duration_seconds=resolved_dur,
                )
                self.db.add_history(
                    item["source_type"],
                    resolved_title or item["source"],
                    source=item["source"],
                    status="stopped" if reason == "stop" else "skipped",
                    details=f"Interrupted ({reason or 'stopped_early'})",
                )
                if reason == "stop":
                    self._bt_session_opened = False
                    self._disconnect_bt_if_needed()
            else:
                if repeat_mode == "one":
                    self.db.update_queue_item_status(
                        item_id,
                        "pending",
                        local_path=resolved_path,
                        title=resolved_title,
                        uploader=resolved_uploader,
                        duration_seconds=resolved_dur,
                    )
                else:
                    self.db.update_queue_item_status(
                        item_id,
                        "played",
                        local_path=resolved_path,
                        title=resolved_title,
                        uploader=resolved_uploader,
                        duration_seconds=resolved_dur,
                    )
                self.db.add_history(
                    item["source_type"],
                    resolved_title or item["source"],
                    source=item["source"],
                    status="completed",
                    details=f"Device: {res.get('device_name', 'Echo')}",
                )
        except Exception as exc:  # noqa: BLE001
            LOG.exception("Queue item %s failed: %s", item_id, exc)
            err_text = str(exc)
            with self._state_lock:
                self._last_error = err_text
                reason = self._interrupt_reason
            if reason != "delete":
                self.db.update_queue_item_status(
                    item_id, "failed", error_message=err_text
                )
            self.db.add_history(
                item["source_type"],
                item.get("title") or item["source"],
                source=item["source"],
                status="failed",
                details=err_text[:400],
            )
        finally:
            with self._state_lock:
                self._active_item_id = None
                self._active_item_snapshot = None
                self._active_stop_event = None
                self._active_pause_event = None
                self._user_paused = False
                self._interrupt_reason = None
                if self._playback_enabled:
                    self._wakeup.set()
