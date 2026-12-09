"""View 3 API router: Local File Playback, Uploads, Bluetooth & Global Settings."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile

from vaani.core import audio_backend as audio_mod

from vaani.context import AppContext, get_ctx
from vaani.db import parse_tag_list
from vaani.schemas import (
    AudioAndGlobalSettingsUpdate,
    LocalDirCreateRequest,
    LocalPlayRequest,
)

router = APIRouter(prefix="/api/local", tags=["local"])


# ---------------------------------------------------------------------------
# Local Directory Bookmarks & File Browser
# ---------------------------------------------------------------------------


@router.get("/dirs")
def list_local_dirs(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    dirs = ctx.db.list_local_dirs()
    for d in dirs:
        d["exists"] = Path(d["path"]).exists()
    return {"dirs": dirs, "uploads_dir": str(ctx.local_service.uploads_dir)}


@router.post("/dirs")
def add_local_dir(
    body: LocalDirCreateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    target = Path(body.path).expanduser().resolve()
    if not target.exists() or not target.is_dir():
        raise HTTPException(
            status_code=400, detail=f"Directory does not exist: {target}"
        )
    entry = ctx.db.add_local_dir(body.label, str(target))
    entry["exists"] = True
    return {"ok": True, "dir": entry}


@router.delete("/dirs/{dir_id}")
def delete_local_dir(dir_id: int, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    if not ctx.db.delete_local_dir(dir_id):
        raise HTTPException(status_code=404, detail="Directory bookmark not found.")
    return {"ok": True, "deleted_id": dir_id}


@router.get("/browse")
def browse_local_files(
    path: str | None = Query(default=None),
    q: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    probe_durations: bool = Query(default=False),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        return ctx.local_service.browse_directory(
            path, query=q, tag=tag, probe_durations=probe_durations
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Audio Upload & Deletion (Uploads Directory Only)
# ---------------------------------------------------------------------------


@router.post("/upload")
async def upload_audio_file(
    file: UploadFile = File(...),
    tags: str = Form(default=""),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    try:
        saved = ctx.local_service.save_uploaded_file(file.filename or "audio.mp3", content)
        parsed_tags = parse_tag_list(tags)
        if parsed_tags:
            assigned = ctx.db.assign_tags_to_media(
                source_type="local",
                source=saved["path"],
                local_path=saved["path"],
                title=saved["stem"],
                duration_seconds=saved.get("duration_seconds"),
                tags=parsed_tags,
            )
            saved["media_key"] = assigned["media_key"]
            saved["tags"] = assigned["tags"]
        else:
            ctx.db.enrich_media_items([saved], default_source_type="local")
        return {"ok": True, "file": saved}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/upload")
def delete_uploaded_audio(
    file_path: str = Query(..., min_length=1),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        resolved = str(Path(file_path).expanduser().resolve())
        ctx.queue_worker.notify_paths_deleted({resolved})
        ctx.local_service.delete_uploaded_file(resolved)
        removed_q = ctx.db.delete_queue_items_matching_path(resolved)
        return {"ok": True, "deleted_path": resolved, "removed_queue_ids": removed_q}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Local File Playback & Dry-Run Plan
# ---------------------------------------------------------------------------


@router.post("/play")
def play_local_file(
    body: LocalPlayRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        target = Path(body.file_path).expanduser().resolve()
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(f"Audio file not found: {target}")

        if body.mode == "dry_run":
            plan = ctx.local_service.dry_run_local_file(
                str(target),
                mac_override=body.mac_override,
                disconnect_after=body.disconnect_after,
                volume_level=body.volume_level,
                sink_volume_percent=body.sink_volume_percent,
                chimes_before=body.chimes_before,
                chimes_after=body.chimes_after,
                sound=body.sound,
            )
            return {"ok": True, "mode": "dry_run", "plan": plan}

        duration = audio_mod.probe_audio_duration(target)
        item = {
            "source_type": "local",
            "source": str(target),
            "title": target.stem,
            "uploader": target.parent.name,
            "video_id": "",
            "duration_seconds": duration,
            "local_path": str(target),
            "keep_cache": True,
            "volume_level": body.volume_level,
            "sink_volume_percent": body.sink_volume_percent,
            "chimes_before": body.chimes_before,
            "chimes_after": body.chimes_after,
        }

        if body.mode == "play_now":
            added = ctx.queue_worker.play_now([item], replace_queue=False)
        else:
            added = ctx.db.enqueue_items([item], play_next=(body.mode == "play_next"))
            ui = ctx.db.get_ui_settings()
            if ui.get("auto_play_on_enqueue") and not ctx.queue_worker.get_state()["worker_active"]:
                ctx.queue_worker.start_playback(replay_if_empty=False)

        return {
            "ok": True,
            "mode": body.mode,
            "item": added[0] if added else None,
            "playback": ctx.queue_worker.get_state(),
        }
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError, NotImplementedError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Bluetooth, Audio Backend & Home Assistant Settings
# ---------------------------------------------------------------------------


@router.get("/settings")
def get_local_and_global_settings(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    cfg = ctx.config_service.get_sanitized()
    return {
        "audio": cfg.get("audio", {}),
        "home_assistant": cfg.get("home_assistant", {}),
    }


@router.put("/settings")
def update_local_and_global_settings(
    body: AudioAndGlobalSettingsUpdate,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        updated = ctx.config_service.update_audio_and_global_config(
            backend=body.backend,
            bluetooth=body.bluetooth.model_dump() if body.bluetooth else None,
            home_assistant=(
                body.home_assistant.model_dump() if body.home_assistant else None
            ),
        )
        return {
            "ok": True,
            "message": "Audio & Home Assistant settings saved to config.json.",
            "audio": updated.get("audio", {}),
            "home_assistant": updated.get("home_assistant", {}),
        }
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
