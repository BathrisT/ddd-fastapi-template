"""Точка входа воркера: `taskiq worker app.entrypoint_worker:broker`.

Обработчики вешает реестр, зависимости отдаёт контейнер — поэтому здесь нет ни
одного импорта-ради-побочного-эффекта. Список задач живёт в одном месте
(`composition/worker_tasks.py`), а не набором import-строк, которые расходятся
между воркером и шедулером молча.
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

broker = QueueComposition.worker(settings)
