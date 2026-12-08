"""Shared application context container attached to ``app.state.ctx``."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fastapi import Request

from vaani.db import Database
from vaani.services.alarm_scheduler import AlarmScheduler
from vaani.services.alexa_service import AlexaService
from vaani.services.config_service import ConfigService
from vaani.services.local_service import LocalService
from vaani.services.news_scheduler import NewsScheduler
from vaani.services.queue_worker import QueueWorker
from vaani.services.service_manager import ServiceManager
from vaani.services.youtube_service import YouTubeService


@dataclass
class AppContext:
    config_path: Path
    data_dir: Path
    db_path: Path
    db: Database
    config_service: ConfigService
    service_manager: ServiceManager
    queue_worker: QueueWorker
    youtube_service: YouTubeService
    news_scheduler: NewsScheduler
    local_service: LocalService
    alexa_service: AlexaService
    alarm_scheduler: AlarmScheduler


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx
