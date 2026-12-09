"""API router for SQLite-backed media tags across YouTube, Cached MP3s, Playlists & Local Audio."""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from vaani.context import AppContext, get_ctx
from vaani.db import parse_tag_list
from vaani.schemas import (
    MediaTagAssignRequest,
    MediaTagBulkAssignRequest,
    MediaTagRemoveRequest,
    TagCreateRequest,
    TagPlayRequest,
    TagUpdateRequest,
)

router = APIRouter(prefix="/api/tags", tags=["tags"])


@router.get("")
def list_tags(
    source_type: str | None = Query(default=None),
    q: str | None = Query(default=None),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    tags = ctx.db.list_tags(source_type=source_type, query=q)
    return {"tags": tags, "count": len(tags)}


@router.post("")
def create_tag(
    body: TagCreateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        tag = ctx.db.create_tag(body.name, color=body.color)
        return {"ok": True, "tag": tag}
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=409, detail=f"Tag '{body.name.strip()}' already exists."
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/items")
def list_tagged_items(
    tag: str | None = Query(default=None, description="Single tag name filter"),
    tags: str | None = Query(default=None, description="Comma-separated tag names"),
    tag_id: int | None = Query(default=None),
    match: str = Query(default="any", pattern="^(any|all)$"),
    source_type: str | None = Query(default=None),
    q: str | None = Query(default=None),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    tag_names: list[str] = []
    if tag:
        tag_names.extend(parse_tag_list(tag))
    if tags:
        tag_names.extend(parse_tag_list(tags))
    items = ctx.db.list_tagged_media(
        tag_names=tag_names or None,
        tag_id=tag_id,
        match=match,
        source_type=source_type,
        query=q,
    )
    return {"items": items, "count": len(items)}


@router.post("/assign")
def assign_tags(
    body: MediaTagAssignRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        result = ctx.db.assign_tags_to_media(
            source_type=body.source_type,
            source=body.source,
            title=body.title,
            uploader=body.uploader,
            video_id=body.video_id,
            local_path=body.local_path,
            duration_seconds=body.duration_seconds,
            media_key=body.media_key,
            tags=body.tags,
        )
        return {"ok": True, **result}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/bulk-assign")
def bulk_assign_tags(
    body: MediaTagBulkAssignRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        results: list[dict[str, Any]] = []
        for item in body.items:
            res = ctx.db.assign_tags_to_media(
                source_type=item.source_type,
                source=item.source,
                title=item.title,
                uploader=item.uploader,
                video_id=item.video_id,
                local_path=item.local_path,
                duration_seconds=item.duration_seconds,
                media_key=item.media_key,
                tags=body.tags,
            )
            results.append(res)
        return {"ok": True, "count": len(results), "results": results}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/unassign")
def unassign_tag_post(
    body: MediaTagRemoveRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    if body.tag_id is None and not body.tag_name:
        raise HTTPException(
            status_code=400, detail="Provide either tag_id or tag_name."
        )
    try:
        res = ctx.db.remove_tag_from_media(
            body.media_key, tag_id=body.tag_id, tag_name=body.tag_name
        )
        return {"ok": True, **res}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/assign")
def unassign_tag_delete(
    media_key: str = Query(..., min_length=1),
    tag_id: int | None = Query(default=None),
    tag_name: str | None = Query(default=None),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    if tag_id is None and not tag_name:
        raise HTTPException(
            status_code=400, detail="Provide either tag_id or tag_name."
        )
    try:
        res = ctx.db.remove_tag_from_media(
            media_key, tag_id=tag_id, tag_name=tag_name
        )
        return {"ok": True, **res}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/{tag_id}")
def update_tag(
    tag_id: int,
    body: TagUpdateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        tag = ctx.db.update_tag(tag_id, name=body.name, color=body.color)
    except sqlite3.IntegrityError as exc:
        raise HTTPException(
            status_code=409, detail="Another tag with that name already exists."
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if tag is None:
        raise HTTPException(status_code=404, detail="Tag not found.")
    return {"ok": True, "tag": tag}


@router.delete("/{tag_id}")
def delete_tag(
    tag_id: int,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    if not ctx.db.delete_tag(tag_id):
        raise HTTPException(status_code=404, detail="Tag not found.")
    return {"ok": True, "deleted_id": tag_id}


@router.post("/{tag_id}/play")
def play_tagged_items(
    tag_id: int,
    body: TagPlayRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    tag = ctx.db.get_tag(tag_id)
    if tag is None:
        raise HTTPException(status_code=404, detail="Tag not found.")

    items = ctx.db.list_tagged_media(tag_id=tag_id, source_type=body.source_type)
    if not items:
        raise HTTPException(
            status_code=400, detail=f"No tracks are tagged with '{tag['name']}'."
        )

    if body.shuffle:
        random.shuffle(items)

    queue_payloads: list[dict[str, Any]] = []
    for it in items:
        st = it["source_type"]
        src = it["source"]
        lp = it.get("local_path") or ""
        vid = it.get("video_id") or ""

        if st == "cached":
            candidate = lp or src
            if candidate and not Path(candidate).exists() and vid:
                # Cache file was pruned/deleted; transparently fall back to YouTube URL
                st = "youtube"
                src = f"https://www.youtube.com/watch?v={vid}"
                lp = ""
            else:
                lp = candidate
        elif st == "local":
            lp = lp or src

        queue_payloads.append(
            {
                "source_type": st,
                "source": src,
                "title": it["title"],
                "uploader": it.get("uploader") or "",
                "video_id": vid,
                "duration_seconds": it.get("duration_seconds"),
                "local_path": lp,
                "keep_cache": True,
            }
        )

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
        "tag_name": tag["name"],
        "enqueued_count": len(added),
        "playback": ctx.queue_worker.get_state(),
    }
