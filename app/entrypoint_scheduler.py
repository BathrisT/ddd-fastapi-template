"""Точка входа шедулера: `taskiq scheduler app.entrypoint_scheduler:scheduler`.

Обработчики вешает реестр, расписание лежит в `interface/worker/schedule.py`.
Контейнер шедулеру не нужен: он ничего не выполняет, только кладёт сообщения в
очередь по времени — тела задач разбирает воркер, у него зависимости и есть.
"""

import sentry_sdk

from app.composition.queue import QueueComposition
from app.config import Settings
from app.logging import setup_logging

settings = Settings.get()

if settings.app.sentry_dsn:
    sentry_sdk.init(
        dsn=settings.app.sentry_dsn,
        environment=settings.app.env,
        traces_sample_rate=0.2,
    )

setup_logging(debug=settings.app.env == "development")

scheduler = QueueComposition.scheduler(settings)
