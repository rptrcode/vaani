"""Service status, systemd restart/stop/reload, playback history, Bluetooth, and log endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from vaani.context import AppContext, get_ctx

router = APIRouter(prefix="/api", tags=["service"])


@router.get("/status")
def get_global_status(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    """Return combined live status for the WebUI top bar, service banner, and Now Playing bar."""
    cfg = ctx.config_service.get_sanitized()
    player_state = ctx.queue_worker.get_state()
    news_status = ctx.news_scheduler.get_status(include_stories=False)
    alarm_status = ctx.alarm_scheduler.get_status()
    svc_status = ctx.service_manager.get_status()
    audio_cfg = cfg.get("audio", {}) or {}
    bt_cfg = audio_cfg.get("bluetooth", {}) or {}

    return {
        "service": svc_status,
        "playback": player_state,
        "news": {
            "daemon_running": news_status["daemon_running"],
            "thread_alive": news_status["thread_alive"],
            "daemon_pid": news_status["daemon_pid"],
            "cached_total": news_status["cached_total"],
            "remaining_in_cycle": news_status["remaining_in_cycle"],
            "next_run_ist": news_status["next_run_ist"],
            "next_run_in_seconds": news_status["next_run_in_seconds"],
            "within_allowed_hours": news_status["within_allowed_hours"],
        },
        "alarms": {
            "enabled": alarm_status["enabled"],
            "running": alarm_status["running"],
            "enabled_count": alarm_status["enabled_count"],
            "next_alarm": alarm_status["next_alarm"],
        },
        "audio_target": {
            "backend": audio_cfg.get("backend", "bluetooth"),
            "device_name": bt_cfg.get("device_name", ""),
            "mac_address": bt_cfg.get("mac_address", ""),
        },
        "config": cfg,
    }


@router.get("/service/status")
def get_service_status(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return {
        "service": ctx.service_manager.get_status(),
        "workers": {
            "news_scheduler": {
                "enabled": ctx.news_scheduler.is_enabled(),
                "running": ctx.news_scheduler.is_running(),
            },
            "alarm_scheduler": ctx.alarm_scheduler.get_status(),
            "audio_queue": {
                "is_playing": ctx.queue_worker.get_state()["is_playing"],
                "is_paused": ctx.queue_worker.get_state()["is_paused"],
                "pending_count": ctx.queue_worker.get_state()["pending_count"],
            },
        },
    }


@router.post("/service/reload")
def reload_service_workers(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return ctx.service_manager.reload_in_place()


@router.post("/service/restart")
def restart_service(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return ctx.service_manager.trigger_restart()


@router.post("/service/stop")
def stop_service(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return ctx.service_manager.trigger_stop()


@router.get("/history")
def get_playback_history(
    category: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    items = ctx.db.list_history(category=category, limit=limit)
    return {"items": items, "count": len(items)}


@router.delete("/history")
def clear_playback_history(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    removed = ctx.db.clear_history()
    return {"ok": True, "removed": removed}


@router.get("/bluetooth/devices")
def list_bluetooth_devices(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    return ctx.local_service.list_bluetooth_devices()


@router.get("/logs")
def get_logs(
    log: str = Query(default="service", pattern="^(service|player|audio|webui)$"),
    lines: int = Query(default=120, ge=10, le=500),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    return ctx.local_service.read_log_tail(log_key=log, lines=lines)
