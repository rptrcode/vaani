"""FastAPI application factory for vaani.

Hosts the WebUI and orchestrates all three in-process background workers:
  1. ``NewsScheduler`` — scheduled Kids Science News briefings
  2. ``QueueWorker`` — YouTube, cached MP3 & local audio playback queue
  3. ``AlarmScheduler`` — IST background notification alarms & reminders
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from vaani import (
    BRAND_NAME,
    DEFAULT_CONFIG_PATH,
    DEFAULT_DATA_DIR,
    PACKAGE_DIR,
    SERVICE_NAME,
    __version__,
)
from vaani.context import AppContext
from vaani.db import Database
from vaani.routers import alexa, local, news, service, tags, youtube
from vaani.services.alarm_scheduler import AlarmScheduler
from vaani.services.alexa_service import AlexaService
from vaani.services.config_service import ConfigService
from vaani.services.local_service import LocalService
from vaani.services.news_scheduler import NewsScheduler
from vaani.services.queue_worker import QueueWorker
from vaani.services.service_manager import ServiceManager
from vaani.services.youtube_service import YouTubeService

STATIC_DIR = PACKAGE_DIR / "static"


def create_app(
    *,
    config_path: Path | None = None,
    data_dir: Path | None = None,
    db_path: Path | None = None,
    play_fn: Callable[..., dict[str, Any]] | None = None,
    start_workers: bool = True,
) -> FastAPI:
    """Create and wire the unified vaani FastAPI application."""
    resolved_config = Path(
        config_path
        or os.environ.get("VAANI_CONFIG")
        or DEFAULT_CONFIG_PATH
    ).resolve()
    resolved_data = Path(
        data_dir
        or os.environ.get("VAANI_DATA_DIR")
        or DEFAULT_DATA_DIR
    ).resolve()
    resolved_db = Path(
        db_path
        or os.environ.get("VAANI_DB")
        or (resolved_data / "webui.db")
    ).resolve()

    db = Database(resolved_db)
    config_service = ConfigService(resolved_config)
    queue_worker = QueueWorker(
        db,
        config_service,
        resolved_data,
        play_fn=play_fn,
        auto_start=False,
    )
    youtube_service = YouTubeService(db, config_service, queue_worker)
    news_scheduler = NewsScheduler(
        db,
        config_service,
        resolved_data,
        queue_worker=queue_worker,
        auto_start=False,
    )
    local_service = LocalService(db, config_service, resolved_data)
    local_service.seed_default_dirs()
    alexa_service = AlexaService(db, config_service, queue_worker=queue_worker)
    alarm_scheduler = AlarmScheduler(
        db, config_service, alexa_service, queue_worker, auto_start=False
    )
    service_manager = ServiceManager(
        unit_name=f"{SERVICE_NAME}.service",
        on_reload_fn=news_scheduler.reload_schedule,
    )
    config_service.add_on_save_callback(service_manager.record_config_change)

    ctx = AppContext(
        config_path=resolved_config,
        data_dir=resolved_data,
        db_path=resolved_db,
        db=db,
        config_service=config_service,
        service_manager=service_manager,
        queue_worker=queue_worker,
        youtube_service=youtube_service,
        news_scheduler=news_scheduler,
        local_service=local_service,
        alexa_service=alexa_service,
        alarm_scheduler=alarm_scheduler,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_workers:
            ctx.queue_worker.start_thread()
            ctx.news_scheduler.start_thread()
            ctx.alarm_scheduler.start_thread()
        try:
            yield
        finally:
            ctx.alarm_scheduler.shutdown()
            ctx.news_scheduler.shutdown()
            ctx.queue_worker.shutdown()

    fastapi_app = FastAPI(
        title=BRAND_NAME,
        description="ವಾಣಿ (Vaani) — Always-on systemd service & WebUI for Amazon Echo: YouTube/Local Audio, Kids Science News, Alarms/Reminders, and Alexa Control.",
        version=__version__,
        lifespan=lifespan,
    )
    fastapi_app.state.ctx = ctx

    @fastapi_app.middleware("http")
    async def no_cache_static_middleware(request: Request, call_next):
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    fastapi_app.include_router(service.router)
    fastapi_app.include_router(youtube.router)
    fastapi_app.include_router(news.router)
    fastapi_app.include_router(local.router)
    fastapi_app.include_router(alexa.router)
    fastapi_app.include_router(tags.router)

    if STATIC_DIR.exists():
        fastapi_app.mount(
            "/static", StaticFiles(directory=str(STATIC_DIR)), name="static"
        )

    @fastapi_app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(str(STATIC_DIR / "index.html"))

    return fastapi_app


# Default ASGI app instance used by `python -m vaani.server` / systemd
app = create_app()
