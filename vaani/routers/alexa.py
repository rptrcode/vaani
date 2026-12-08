"""View 4 API router: Alexa Echo Control (text commands, switches, weather, alarms, settings)."""

from __future__ import annotations

import urllib.error
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from vaani.context import AppContext, get_ctx
from vaani.schemas import (
    AlarmSchedulerToggleRequest,
    AlexaAlarmRequest,
    AlexaControlSettingsUpdate,
    AlexaPresetCreateRequest,
    AlexaPresetTriggerRequest,
    AlexaPresetUpdateRequest,
    AlexaSoundRequest,
    AlexaTextCommandRequest,
    AlexaVolumeRequest,
    AlexaWeatherRequest,
    ScheduledAlarmCreateRequest,
    ScheduledAlarmImportRequest,
    ScheduledAlarmTriggerRequest,
    ScheduledAlarmUpdateRequest,
)
from vaani.services.alarm_scheduler import (
    ALARM_EXAMPLES,
    compute_next_fire_ist,
    validate_time_hm,
)

router = APIRouter(prefix="/api/alexa", tags=["alexa"])


@router.get("/overview")
def get_alexa_overview(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return ctx.alexa_service.get_overview()


@router.post("/command")
def send_alexa_text_command(
    body: AlexaTextCommandRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        res = ctx.alexa_service.send_text_command(
            body.command,
            dry_run=body.dry_run,
            device_id_override=body.device_id,
            chimes_before=body.chimes_before,
            sound=body.sound,
        )
        return {"ok": True, **res}
    except (ValueError, RuntimeError, urllib.error.URLError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/presets/{preset_id}/trigger")
def trigger_alexa_preset(
    preset_id: int,
    body: AlexaPresetTriggerRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        res = ctx.alexa_service.trigger_preset(
            preset_id, action=body.action, dry_run=body.dry_run
        )
        return {"ok": True, **res}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError, urllib.error.URLError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/alarm")
def set_alexa_alarm(
    body: AlexaAlarmRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        res = ctx.alexa_service.set_alarm_or_timer(
            kind=body.kind,
            time_str=body.time,
            recurrence=body.recurrence,
            duration_minutes=body.duration_minutes,
            duration_seconds=body.duration_seconds,
            label=body.label,
            dry_run=body.dry_run,
        )
        return {"ok": True, **res}
    except (ValueError, RuntimeError, urllib.error.URLError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/weather")
def announce_alexa_weather(
    body: AlexaWeatherRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        res = ctx.alexa_service.announce_weather(
            mode=body.mode,
            location=body.location,
            dry_run=body.dry_run,
        )
        return {"ok": True, **res}
    except (ValueError, RuntimeError, urllib.error.URLError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/volume")
def set_alexa_volume(
    body: AlexaVolumeRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        res = ctx.alexa_service.set_volume(body.volume_level, dry_run=body.dry_run)
        return {"ok": True, **res}
    except (ValueError, RuntimeError, urllib.error.URLError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/sound")
def play_alexa_sound(
    body: AlexaSoundRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        res = ctx.alexa_service.play_sound(
            sound=body.sound, count=body.count, dry_run=body.dry_run
        )
        return {"ok": True, **res}
    except (ValueError, RuntimeError, urllib.error.URLError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Preset / Smart Switch Management (CRUD)
# ---------------------------------------------------------------------------


@router.get("/presets")
def list_alexa_presets(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return {"presets": ctx.db.list_alexa_presets()}


@router.post("/presets")
def create_alexa_preset(
    body: AlexaPresetCreateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        preset = ctx.db.create_alexa_preset(
            name=body.name,
            category=body.category,
            command_text=body.command_text,
            off_command_text=body.off_command_text,
            icon=body.icon,
        )
        return {"ok": True, "preset": preset}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/presets/{preset_id}")
def update_alexa_preset(
    preset_id: int,
    body: AlexaPresetUpdateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        preset = ctx.db.update_alexa_preset(
            preset_id,
            name=body.name,
            category=body.category,
            command_text=body.command_text,
            off_command_text=body.off_command_text,
            icon=body.icon,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if preset is None:
        raise HTTPException(status_code=404, detail="Alexa preset not found.")
    return {"ok": True, "preset": preset}


@router.delete("/presets/{preset_id}")
def delete_alexa_preset(preset_id: int, ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    if not ctx.db.delete_alexa_preset(preset_id):
        raise HTTPException(status_code=404, detail="Alexa preset not found.")
    return {"ok": True, "deleted_id": preset_id}


@router.post("/presets/reset")
def reset_alexa_presets(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    presets = ctx.db.reset_default_alexa_presets()
    return {"ok": True, "presets": presets}


# ---------------------------------------------------------------------------
# Alexa Control Settings
# ---------------------------------------------------------------------------


@router.put("/settings")
def update_alexa_settings(
    body: AlexaControlSettingsUpdate,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        overview = ctx.alexa_service.update_control_settings(body.model_dump())
        return {
            "ok": True,
            "message": "Alexa control settings saved.",
            "overview": overview,
        }
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Scheduled Notification Alarms & Configurable Reminders (Background Engine)
# ---------------------------------------------------------------------------


def _enrich_alarm(alarm: dict[str, Any]) -> dict[str, Any]:
    out = dict(alarm)
    out["enabled"] = bool(out.get("enabled"))
    nxt = compute_next_fire_ist(out)
    out["next_run_ist"] = nxt.strftime("%Y-%m-%d %I:%M %p IST") if nxt else ""
    return out


@router.get("/alarms")
def list_scheduled_alarms(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    alarms = [_enrich_alarm(a) for a in ctx.db.list_scheduled_alarms()]
    cache = ctx.youtube_service.list_cache()
    return {
        "alarms": alarms,
        "scheduler": ctx.alarm_scheduler.get_status(),
        "examples": ALARM_EXAMPLES,
        "cached_tracks": cache.get("tracks", []),
    }


@router.post("/alarms")
def create_scheduled_alarm(
    body: ScheduledAlarmCreateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        payload = body.model_dump()
        payload["time_hm"] = validate_time_hm(payload["time_hm"])
        alarm = ctx.db.create_scheduled_alarm(payload)
        return {
            "ok": True,
            "alarm": _enrich_alarm(alarm),
            "scheduler": ctx.alarm_scheduler.get_status(),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/alarms/{alarm_id}")
def update_scheduled_alarm(
    alarm_id: int,
    body: ScheduledAlarmUpdateRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        payload = body.model_dump()
        if payload.get("time_hm") is not None:
            payload["time_hm"] = validate_time_hm(payload["time_hm"])
        alarm = ctx.db.update_scheduled_alarm(alarm_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if alarm is None:
        raise HTTPException(status_code=404, detail="Scheduled alarm not found.")
    return {
        "ok": True,
        "alarm": _enrich_alarm(alarm),
        "scheduler": ctx.alarm_scheduler.get_status(),
    }


@router.delete("/alarms/{alarm_id}")
def delete_scheduled_alarm(
    alarm_id: int, ctx: AppContext = Depends(get_ctx)
) -> dict[str, Any]:
    if not ctx.db.delete_scheduled_alarm(alarm_id):
        raise HTTPException(status_code=404, detail="Scheduled alarm not found.")
    return {
        "ok": True,
        "deleted_id": alarm_id,
        "scheduler": ctx.alarm_scheduler.get_status(),
    }


@router.post("/alarms/{alarm_id}/trigger")
def trigger_scheduled_alarm(
    alarm_id: int,
    body: ScheduledAlarmTriggerRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        res = ctx.alarm_scheduler.trigger_alarm(
            alarm_id, dry_run=body.dry_run, background=body.background
        )
        return {"ok": True, **res}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/alarms/{alarm_id}/sync-reminder")
def sync_alarm_to_alexa_reminder(
    alarm_id: int,
    body: ScheduledAlarmTriggerRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        res = ctx.alarm_scheduler.sync_to_alexa_reminder(
            alarm_id, dry_run=body.dry_run
        )
        return {"ok": True, **res}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError, urllib.error.URLError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/alarms/import")
def import_scheduled_alarms(
    body: ScheduledAlarmImportRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        if body.replace_existing:
            for existing in ctx.db.list_scheduled_alarms():
                ctx.db.delete_scheduled_alarm(int(existing["id"]))
        created: list[dict[str, Any]] = []
        for item in body.alarms:
            payload = item.model_dump()
            payload["time_hm"] = validate_time_hm(payload["time_hm"])
            created.append(_enrich_alarm(ctx.db.create_scheduled_alarm(payload)))
        return {
            "ok": True,
            "imported_count": len(created),
            "alarms": created,
            "scheduler": ctx.alarm_scheduler.get_status(),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/alarms/export")
def export_scheduled_alarms(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    export_fields = (
        "name",
        "time_hm",
        "recurrence",
        "days_of_week",
        "enabled",
        "notification_message",
        "notify_mode",
        "chimes_before",
        "chimes_after",
        "chime_sound",
        "volume_level",
        "alexa_command",
        "audio_source",
    )
    rows = ctx.db.list_scheduled_alarms()
    exported = []
    for row in rows:
        item = {k: row.get(k) for k in export_fields}
        item["enabled"] = bool(item["enabled"])
        exported.append(item)
    return {"alarms": exported}


@router.post("/alarms/scheduler")
def toggle_alarm_scheduler(
    body: AlarmSchedulerToggleRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    status = ctx.alarm_scheduler.set_enabled(body.enabled)
    return {"ok": True, "scheduler": status}
