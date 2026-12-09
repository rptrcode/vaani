"""YouTube URL resolution, caching, and MP3 cache management service."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from vaani import REPO_ROOT
from vaani.core import audio_backend as audio_mod
from vaani.core import home_assistant as ha_mod
from vaani.core import youtube as yt_mod
from vaani.db import Database
from vaani.services.config_service import ConfigService
from vaani.services.queue_worker import QueueWorker


class YouTubeService:
    """Manages YouTube URL extraction, cached MP3 library, and cache deletion."""

    def __init__(
        self,
        db: Database,
        config_service: ConfigService,
        queue_worker: QueueWorker,
    ) -> None:
        self.db = db
        self.config_service = config_service
        self.queue_worker = queue_worker

    def get_cache_dir(self) -> Path:
        cfg = self.config_service.load()
        yt_cfg = (cfg.get("audio", {}) or {}).get("youtube", {}) or {}
        return yt_mod.resolve_cache_dir(yt_cfg, repo_root=REPO_ROOT)

    def resolve_url(
        self,
        url: str,
        *,
        allow_playlist: bool = False,
        fetch_metadata_on_cache_hit: bool = True,
    ) -> list[dict[str, Any]]:
        cleaned = url.strip()
        if not yt_mod.is_url(cleaned):
            raise ValueError("Please enter a valid http:// or https:// YouTube URL.")
        cfg = self.config_service.load()
        yt_cfg = (cfg.get("audio", {}) or {}).get("youtube", {}) or {}
        cache_dir = yt_mod.resolve_cache_dir(yt_cfg, repo_root=REPO_ROOT)
        timeout = min(120.0, float(yt_cfg.get("download_timeout_seconds", 300)))
        entries = yt_mod.resolve_url_entries(
            cleaned,
            cache_dir,
            allow_playlist=allow_playlist,
            fetch_metadata_on_cache_hit=fetch_metadata_on_cache_hit,
            timeout=timeout,
        )
        return [
            {
                "source_type": "cached" if e.cached_path else "youtube",
                "source": str(e.cached_path) if e.cached_path else e.url,
                "url": e.url,
                "video_id": e.video_id or "",
                "title": e.title,
                "uploader": e.uploader or "",
                "duration_seconds": e.duration_seconds,
                "duration_label": audio_mod.format_duration(e.duration_seconds),
                "cached": e.cached_path is not None,
                "local_path": str(e.cached_path) if e.cached_path else "",
            }
            for e in entries
        ]

    def download_url_to_cache(
        self,
        url: str,
        *,
        allow_playlist: bool = False,
    ) -> list[dict[str, Any]]:
        cleaned = url.strip()
        if not yt_mod.is_url(cleaned):
            raise ValueError("Please enter a valid http:// or https:// YouTube URL.")
        cfg = self.config_service.load()
        yt_cfg = (cfg.get("audio", {}) or {}).get("youtube", {}) or {}
        cache_dir = yt_mod.resolve_cache_dir(yt_cfg, repo_root=REPO_ROOT)
        audio_quality = str(yt_cfg.get("audio_quality", "0") or "0")
        embed_thumbnail = bool(yt_cfg.get("embed_thumbnail", True))
        embed_metadata = bool(yt_cfg.get("embed_metadata", True))
        timeout = max(30.0, float(yt_cfg.get("download_timeout_seconds", 300)))

        entries = yt_mod.resolve_url_entries(
            cleaned,
            cache_dir,
            allow_playlist=allow_playlist,
            fetch_metadata_on_cache_hit=False,
            timeout=min(timeout, 120.0),
        )
        results: list[dict[str, Any]] = []
        for entry in entries:
            track = yt_mod.fetch_or_get_cached_mp3(
                entry,
                cache_dir,
                audio_quality=audio_quality,
                embed_thumbnail=embed_thumbnail,
                embed_metadata=embed_metadata,
                timeout=timeout,
            )
            if track is None:
                continue
            results.append(
                {
                    "path": str(track.path),
                    "title": track.title,
                    "uploader": track.uploader or "Unknown",
                    "video_id": track.video_id or "",
                    "from_cache": track.from_cache,
                    "source_url": track.source_url,
                }
            )
        max_files = yt_cfg.get("max_cache_files")
        if max_files:
            yt_mod.prune_cache(cache_dir, max_files)
        return results

    def list_cache(
        self,
        *,
        query: str | None = None,
        uploader: str | None = None,
        tag: str | None = None,
    ) -> dict[str, Any]:
        cache_dir = self.get_cache_dir()
        all_tracks = yt_mod.list_cached_tracks(cache_dir)
        uploaders = sorted({t.uploader for t in all_tracks}, key=str.lower)

        filtered = (
            yt_mod.list_cached_tracks(cache_dir, query=query, uploader=uploader)
            if (query or uploader)
            else all_tracks
        )
        track_dicts = [
            {
                "source_type": "cached",
                "path": str(t.path),
                "title": t.title,
                "uploader": t.uploader,
                "video_id": t.video_id or "",
                "size_bytes": t.size_bytes,
                "size_label": ha_mod.format_size_mb(t.size_bytes),
            }
            for t in filtered
        ]
        self.db.enrich_media_items(track_dicts, default_source_type="cached")

        tag_norm = " ".join(str(tag or "").strip().split()).lower()
        if tag_norm:
            track_dicts = [
                tr
                for tr in track_dicts
                if any(tg["name"].lower() == tag_norm for tg in tr.get("tags", []))
            ]

        total_bytes = sum(t.size_bytes for t in all_tracks)
        filtered_bytes = sum(int(tr["size_bytes"]) for tr in track_dicts)

        return {
            "cache_dir": str(cache_dir),
            "exists": cache_dir.exists(),
            "total_tracks": len(all_tracks),
            "total_size_bytes": total_bytes,
            "total_size_label": ha_mod.format_size_mb(total_bytes),
            "filtered_tracks": len(track_dicts),
            "filtered_size_label": ha_mod.format_size_mb(filtered_bytes),
            "uploaders": uploaders,
            "tracks": track_dicts,
        }

    def delete_cache_files(
        self,
        paths: list[str],
        *,
        remove_from_queue: bool = True,
        remove_from_playlists: bool = False,
    ) -> dict[str, Any]:
        cache_dir = self.get_cache_dir().resolve()
        deleted_paths: list[str] = []
        skipped: list[dict[str, str]] = []
        deleted_video_ids: set[str] = set()
        removed_queue_ids: list[int] = []
        removed_playlist_items = 0

        resolved_targets: list[tuple[Path, str | None]] = []
        for raw_path in paths:
            try:
                target = Path(raw_path).expanduser().resolve()
            except OSError as exc:
                skipped.append({"path": raw_path, "reason": str(exc)})
                continue
            # Safety check: only allow deleting files strictly inside cache_dir
            try:
                target.relative_to(cache_dir)
            except ValueError:
                skipped.append(
                    {
                        "path": raw_path,
                        "reason": f"Path is outside YouTube cache directory ({cache_dir})",
                    }
                )
                continue
            if not target.exists() or not target.is_file():
                skipped.append({"path": str(target), "reason": "File not found"})
                continue
            parsed = yt_mod.parse_cached_track(target, cache_dir)
            if parsed.video_id:
                deleted_video_ids.add(parsed.video_id)
            resolved_targets.append((target, parsed.video_id))

        # Stop playback immediately if any target is currently playing
        if resolved_targets:
            self.queue_worker.notify_paths_deleted(
                {str(p) for p, _ in resolved_targets},
                video_ids=deleted_video_ids,
            )

        for target, vid in resolved_targets:
            try:
                target.unlink()
                deleted_paths.append(str(target))
                parent = target.parent
                if parent != cache_dir and parent.exists() and not any(parent.iterdir()):
                    parent.rmdir()
            except OSError as exc:
                skipped.append({"path": str(target), "reason": str(exc)})
                continue

            if remove_from_queue:
                removed_queue_ids.extend(
                    self.db.delete_queue_items_matching_path(str(target), video_id=vid)
                )
            if remove_from_playlists:
                removed_playlist_items += self.db.delete_playlist_items_matching_path(
                    str(target)
                )

        return {
            "deleted_count": len(deleted_paths),
            "deleted_paths": deleted_paths,
            "removed_queue_ids": removed_queue_ids,
            "removed_playlist_items": removed_playlist_items,
            "skipped": skipped,
        }

    def prune_cache(self, max_files: int) -> dict[str, Any]:
        cache_dir = self.get_cache_dir()
        removed = yt_mod.prune_cache(cache_dir, max_files)
        return {
            "cache_dir": str(cache_dir),
            "max_files": max_files,
            "removed_count": removed,
        }
