"""View 1 API router: YouTube URLs, Playlists, Queue Maintenance, Cache & Settings."""

from __future__ import annotations

import random
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from vaani.context import AppContext, get_ctx
from vaani.db import parse_tag_list
from vaani.schemas import (
    CacheDeleteRequest,
    CachePruneRequest,
    PlaylistAddItemRequest,
    PlaylistCreateRequest,
    PlaylistPlayRequest,
    PlaylistUpdateRequest,
    QueueAddRequest,
    QueueClearRequest,
    QueueControlSettingsUpdate,
    QueueMoveRequest,
    QueueReorderRequest,
    YouTubeAddRequest,
    YouTubeResolveRequest,
    YouTubeSettingsUpdate,
)

router = APIRouter(prefix="/api/youtube", tags=["youtube"])


# ---------------------------------------------------------------------------
# YouTube URL Resolution & Adding
# ---------------------------------------------------------------------------


@router.post("/resolve")
def resolve_youtube_url(
    body: YouTubeResolveRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        entries = ctx.youtube_service.resolve_url(
            body.url, allow_playlist=body.allow_playlist
        )
        return {"entries": entries, "count": len(entries)}
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/add")
def add_youtube_url(
    body: YouTubeAddRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    """Add a YouTube video or playlist URL to the queue, cache, or a saved playlist."""
    try:
        initial_tags = parse_tag_list(body.tags)

        if body.mode == "download_only":
            downloaded = ctx.youtube_service.download_url_to_cache(
                body.url, allow_playlist=body.allow_playlist
            )
            if initial_tags and downloaded:
                for tr in downloaded:
                    ctx.db.assign_tags_to_media(
                        source_type="cached",
                        source=tr["path"],
                        local_path=tr["path"],
                        title=tr["title"],
                        uploader=tr["uploader"],
                        video_id=tr["video_id"],
                        tags=initial_tags,
                    )
            if body.playlist_id is not None and downloaded:
                ctx.db.add_playlist_items(
                    body.playlist_id,
                    [
                        {
                            "source_type": "cached",
                            "source": tr["path"],
                            "title": tr["title"],
                            "uploader": tr["uploader"],
                            "video_id": tr["video_id"],
                        }
                        for tr in downloaded
                    ],
                )
            return {
                "ok": True,
                "mode": "download_only",
                "count": len(downloaded),
                "tracks": downloaded,
            }

        resolved = ctx.youtube_service.resolve_url(
            body.url,
            allow_playlist=body.allow_playlist,
            fetch_metadata_on_cache_hit=False,
        )
        if not resolved:
            raise HTTPException(
                status_code=400, detail="No playable tracks were resolved from URL."
            )

        cfg = ctx.config_service.load()
        default_keep = bool(
            ((cfg.get("audio", {}) or {}).get("youtube", {}) or {}).get("keep_cache", True)
        )
        effective_keep = default_keep if body.keep_cache is None else body.keep_cache

        queue_payloads = [
            {
                "source_type": entry["source_type"],
                "source": entry["source"],
                "title": entry["title"],
                "uploader": entry["uploader"],
                "video_id": entry["video_id"],
                "duration_seconds": entry["duration_seconds"],
                "local_path": entry["local_path"],
                "keep_cache": effective_keep,
                "volume_level": body.volume_level,
                "sink_volume_percent": body.sink_volume_percent,
                "chimes_before": body.chimes_before,
                "chimes_after": body.chimes_after,
            }
            for entry in resolved
        ]

        if initial_tags:
            for qp in queue_payloads:
                ctx.db.assign_tags_to_media(
                    source_type=qp["source_type"],
                    source=qp["source"],
                    local_path=qp["local_path"],
                    title=qp["title"],
                    uploader=qp["uploader"],
                    video_id=qp["video_id"],
                    duration_seconds=qp["duration_seconds"],
                    tags=initial_tags,
                )

        if body.playlist_id is not None:
            ctx.db.add_playlist_items(body.playlist_id, queue_payloads)

        if body.mode == "play_now":
            added = ctx.queue_worker.play_now(queue_payloads, replace_queue=False)
        else:
            added = ctx.db.enqueue_items(
                queue_payloads,
                play_next=(body.mode == "play_next"),
            )
            ui = ctx.db.get_ui_settings()
            if ui.get("auto_play_on_enqueue") and not ctx.queue_worker.get_state()["worker_active"]:
                ctx.queue_worker.start_playback(replay_if_empty=False)

        ctx.db.enrich_media_items(added)
        return {
            "ok": True,
            "mode": body.mode,
            "count": len(added),
            "items": added,
            "playback": ctx.queue_worker.get_state(),
        }
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Queue Maintenance & Playback Controls
# ---------------------------------------------------------------------------


@router.get("/queue")
def get_queue(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    items = ctx.db.list_queue(include_history=True)
    ctx.db.enrich_media_items(items)
    return {
        "items": items,
        "playback": ctx.queue_worker.get_state(),
    }


@router.post("/queue")
def add_to_queue(
    body: QueueAddRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    payloads = [item.model_dump() for item in body.items]
    for item in body.items:
        item_tags = parse_tag_list(item.tags)
        if item_tags:
            ctx.db.assign_tags_to_media(
                source_type=item.source_type,
                source=item.source,
                local_path=item.local_path,
                title=item.title or "",
                uploader=item.uploader,
                video_id=item.video_id,
                duration_seconds=item.duration_seconds,
                tags=item_tags,
            )
    if body.mode == "play_now":
        added = ctx.queue_worker.play_now(payloads, replace_queue=False)
    else:
        added = ctx.db.enqueue_items(
            payloads,
            play_next=(body.mode == "play_next"),
        )
        ui = ctx.db.get_ui_settings()
        if ui.get("auto_play_on_enqueue") and not ctx.queue_worker.get_state()["worker_active"]:
            ctx.queue_worker.start_playback(replay_if_empty=False)
    ctx.db.enrich_media_items(added)
    return {
        "ok": True,
        "added": added,
        "playback": ctx.queue_worker.get_state(),
    }


@router.post("/queue/play")
def play_queue(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    state = ctx.queue_worker.start_playback(replay_if_empty=True)
    return {"ok": True, "playback": state}


@router.post("/queue/pause")
def pause_or_resume_playback(
    paused: bool | None = Query(default=None),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    if paused is True:
        state = ctx.queue_worker.pause()
    elif paused is False:
        state = ctx.queue_worker.resume()
    else:
        state = ctx.queue_worker.toggle_pause()
    return {"ok": True, "playback": state}


@router.post("/queue/stop")
def stop_playback(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    state = ctx.queue_worker.stop(disconnect_bt=True)
    return {"ok": True, "playback": state}


@router.post("/queue/skip")
def skip_track(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    state = ctx.queue_worker.skip_next()
    return {"ok": True, "playback": state}


@router.post("/queue/{item_id}/play")
def play_specific_queue_item(
    item_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    item = ctx.queue_worker.play_queue_item(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Queue item not found.")
    return {"ok": True, "item": item, "playback": ctx.queue_worker.get_state()}


@router.post("/queue/{item_id}/move")
def move_queue_item(
    item_id: int,
    body: QueueMoveRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    items = ctx.db.move_queue_item(item_id, body.direction)
    return {"ok": True, "items": items}


@router.put("/queue/reorder")
def reorder_queue(
    body: QueueReorderRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    items = ctx.db.reorder_queue(body.ordered_ids)
    return {"ok": True, "items": items}


@router.delete("/queue/{item_id}")
def delete_queue_item(
    item_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    deleted = ctx.queue_worker.remove_queue_item(item_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Queue item not found.")
    return {"ok": True, "deleted_id": item_id, "playback": ctx.queue_worker.get_state()}


@router.post("/queue/clear")
def clear_queue(
    body: QueueClearRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    removed = ctx.queue_worker.clear_queue(scope=body.scope)
    return {
        "ok": True,
        "removed": removed,
        "scope": body.scope,
        "playback": ctx.queue_worker.get_state(),
    }


@router.patch("/queue/controls")
def update_queue_controls(
    body: QueueControlSettingsUpdate,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    settings = ctx.db.set_ui_settings(updates)
    return {"ok": True, "ui_settings": settings, "playback": ctx.queue_worker.get_state()}


# ---------------------------------------------------------------------------
# Saved Playlists (SQLite)
# ---------------------------------------------------------------------------


@router.get("/playlists")
def list_playlists(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return {"playlists": ctx.db.list_playlists()}


@router.post("/playlists")
def create_playlist(
    body: PlaylistCreateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        pl = ctx.db.create_playlist(body.name, body.description)
        return {"ok": True, "playlist": pl}
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=409, detail=f"A playlist named '{body.name}' already exists."
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/playlists/{playlist_id}")
def get_playlist(playlist_id: int, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    pl = ctx.db.get_playlist(playlist_id)
    if pl is None:
        raise HTTPException(status_code=404, detail="Playlist not found.")
    ctx.db.enrich_media_items(pl.get("items") or [])
    return {"playlist": pl}


@router.patch("/playlists/{playlist_id}")
def update_playlist(
    playlist_id: int,
    body: PlaylistUpdateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        pl = ctx.db.update_playlist(
            playlist_id, name=body.name, description=body.description
        )
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=409, detail="Another playlist with that name already exists."
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if pl is None:
        raise HTTPException(status_code=404, detail="Playlist not found.")
    return {"ok": True, "playlist": pl}


@router.delete("/playlists/{playlist_id}")
def delete_playlist(playlist_id: int, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    if not ctx.db.delete_playlist(playlist_id):
        raise HTTPException(status_code=404, detail="Playlist not found.")
    return {"ok": True, "deleted_id": playlist_id}


@router.post("/playlists/{playlist_id}/items")
def add_playlist_item(
    playlist_id: int,
    body: PlaylistAddItemRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    if body.source_type == "youtube" and (body.allow_playlist or not body.title):
        try:
            entries = ctx.youtube_service.resolve_url(
                body.source,
                allow_playlist=body.allow_playlist,
                fetch_metadata_on_cache_hit=False,
            )
            items_to_add = [
                {
                    "source_type": e["source_type"],
                    "source": e["source"],
                    "title": e["title"],
                    "uploader": e["uploader"],
                    "video_id": e["video_id"],
                    "duration_seconds": e["duration_seconds"],
                }
                for e in entries
            ]
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        items_to_add = [
            {
                "source_type": body.source_type,
                "source": body.source,
                "title": body.title or body.source,
                "uploader": body.uploader,
                "video_id": body.video_id,
                "duration_seconds": body.duration_seconds,
            }
        ]

    pl = ctx.db.add_playlist_items(playlist_id, items_to_add)
    if pl is None:
        raise HTTPException(status_code=404, detail="Playlist not found.")
    return {"ok": True, "playlist": pl, "added_count": len(items_to_add)}


@router.put("/playlists/{playlist_id}/items/reorder")
def reorder_playlist_items(
    playlist_id: int,
    body: QueueReorderRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    pl = ctx.db.reorder_playlist_items(playlist_id, body.ordered_ids)
    if pl is None:
        raise HTTPException(status_code=404, detail="Playlist not found.")
    return {"ok": True, "playlist": pl}


@router.delete("/playlists/{playlist_id}/items/{item_id}")
def delete_playlist_item(
    playlist_id: int,
    item_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    pl = ctx.db.delete_playlist_item(playlist_id, item_id)
    if pl is None:
        raise HTTPException(status_code=404, detail="Playlist not found.")
    return {"ok": True, "playlist": pl}


@router.post("/playlists/{playlist_id}/play")
def play_saved_playlist(
    playlist_id: int,
    body: PlaylistPlayRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    pl = ctx.db.get_playlist(playlist_id)
    if pl is None:
        raise HTTPException(status_code=404, detail="Playlist not found.")
    items = list(pl.get("items", []))
    if not items:
        raise HTTPException(status_code=400, detail="Playlist has no tracks.")
    if body.shuffle:
        random.shuffle(items)

    queue_payloads = [
        {
            "source_type": it["source_type"],
            "source": it["source"],
            "title": it["title"],
            "uploader": it["uploader"],
            "video_id": it["video_id"],
            "duration_seconds": it["duration_seconds"],
            "local_path": it["source"] if it["source_type"] in {"cached", "local"} else "",
            "keep_cache": True,
        }
        for it in items
    ]
    if body.start_playback:
        added = ctx.queue_worker.play_now(
            queue_payloads, replace_queue=body.replace_queue
        )
    else:
        added = ctx.db.enqueue_items(
            queue_payloads, replace_queue=body.replace_queue
        )
    return {
        "ok": True,
        "playlist_name": pl["name"],
        "enqueued_count": len(added),
        "playback": ctx.queue_worker.get_state(),
    }


# ---------------------------------------------------------------------------
# Cached MP3 Library & Cache Maintenance
# ---------------------------------------------------------------------------


@router.get("/cache")
def list_youtube_cache(
    q: str | None = Query(default=None),
    uploader: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    return ctx.youtube_service.list_cache(query=q, uploader=uploader, tag=tag)


@router.post("/cache/delete")
def delete_cache_items(
    body: CacheDeleteRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    result = ctx.youtube_service.delete_cache_files(
        body.paths,
        remove_from_queue=body.remove_from_queue,
        remove_from_playlists=body.remove_from_playlists,
    )
    return {"ok": True, **result, "playback": ctx.queue_worker.get_state()}


@router.post("/cache/prune")
def prune_cache(
    body: CachePruneRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    result = ctx.youtube_service.prune_cache(body.max_files)
    return {"ok": True, **result}


# ---------------------------------------------------------------------------
# YouTube & Queue Configurable Settings
# ---------------------------------------------------------------------------


@router.get("/settings")
def get_youtube_settings(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    cfg = ctx.config_service.load()
    yt_cfg = (cfg.get("audio", {}) or {}).get("youtube", {}) or {}
    return {
        "youtube": yt_cfg,
        "ui_settings": ctx.db.get_ui_settings(),
    }


@router.put("/settings")
def update_youtube_settings(
    body: YouTubeSettingsUpdate,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    data = body.model_dump()
    ui_keys = {
        "repeat_mode",
        "shuffle",
        "keep_connected_between_tracks",
        "auto_play_on_enqueue",
    }
    yt_updates = {k: v for k, v in data.items() if k not in ui_keys}
    ui_updates = {k: v for k, v in data.items() if k in ui_keys and v is not None}
    try:
        yt_cfg = ctx.config_service.update_youtube_config(yt_updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    ui_cfg = ctx.db.set_ui_settings(ui_updates) if ui_updates else ctx.db.get_ui_settings()
    return {"ok": True, "youtube": yt_cfg, "ui_settings": ui_cfg}
