"""View 2 API router: Kids Science News (messages, timer/schedule, sources, chimes, controls)."""

from __future__ import annotations

import urllib.error
import xml.etree.ElementTree as ET
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from vaani.context import AppContext, get_ctx
from vaani.schemas import (
    FeedTestRequest,
    NewsFullConfigUpdate,
    NewsPlayNowRequest,
    NewsStartRequest,
    SpeakCustomRequest,
)

router = APIRouter(prefix="/api/news", tags=["news"])


@router.get("/status")
def get_news_status(
    include_stories: bool = Query(default=True),
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    return ctx.news_scheduler.get_status(include_stories=include_stories)


@router.post("/start")
def start_news_scheduler(
    body: NewsStartRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        res = ctx.news_scheduler.start_daemon(play_immediately=body.play_immediately)
        return {"ok": True, **res, "status": ctx.news_scheduler.get_status(include_stories=False)}
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/stop")
def stop_news_scheduler(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    try:
        res = ctx.news_scheduler.stop_daemon()
        return {"ok": True, **res, "status": ctx.news_scheduler.get_status(include_stories=False)}
    except OSError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/fetch")
def fetch_news_feeds(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    result = ctx.news_scheduler.fetch_feeds()
    return {
        "ok": result["count"] > 0,
        "result": result,
        "status": ctx.news_scheduler.get_status(include_stories=True),
    }


@router.post("/test-feed")
def test_news_feed(
    body: FeedTestRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        return ctx.news_scheduler.test_feed(
            body.url, timeout_seconds=body.timeout_seconds
        )
    except (ValueError, urllib.error.URLError, TimeoutError, ET.ParseError, OSError) as exc:
        raise HTTPException(status_code=400, detail=f"Feed test failed: {exc}") from exc


@router.post("/play-now")
def play_news_now(
    body: NewsPlayNowRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        batch = ctx.news_scheduler.play_now(
            dry_run=body.dry_run,
            skip_announcement=body.skip_announcement,
            no_chimes=body.no_chimes,
            chimes_before=body.chimes_before,
            chimes_before_outro=body.chimes_before_outro,
            chimes_after=body.chimes_after,
            sound=body.sound,
        )
        return {"ok": True, "dry_run": body.dry_run, "batch": batch}
    except (RuntimeError, urllib.error.URLError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/speak")
def speak_custom_message(
    body: SpeakCustomRequest,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        result = ctx.news_scheduler.speak_custom(
            text=body.text,
            dry_run=body.dry_run,
            chimes_before=body.chimes_before,
            chimes_after=body.chimes_after,
            sound=body.sound,
        )
        return {"ok": True, "dry_run": body.dry_run, "result": result}
    except (RuntimeError, urllib.error.URLError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/reset-cursor")
def reset_story_cursor(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
    res = ctx.news_scheduler.reset_story_cursor()
    return {"ok": True, **res}


@router.put("/config")
def update_news_config(
    body: NewsFullConfigUpdate,
    ctx: AppContext = Depends(get_ctx),
) -> dict[str, Any]:
    try:
        ctx.config_service.update_news_config(
            schedule=body.schedule.model_dump() if body.schedule else None,
            announcements=body.announcements.model_dump() if body.announcements else None,
            news=body.news.model_dump() if body.news else None,
            chimes=body.chimes.model_dump() if body.chimes else None,
        )
        return {
            "ok": True,
            "message": "Kids Science News configuration saved to config.json.",
            "status": ctx.news_scheduler.get_status(include_stories=False),
        }
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
