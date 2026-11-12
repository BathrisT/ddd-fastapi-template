"""Подключение графа зависимостей и его времени жизни к HTTP-приложению."""

from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager

from dishka import Provider
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI

from app.composition.container import AppContainer
from app.composition.worker_tasks import WorkerTasks
from app.config import Settings
from app.infrastructure.worker.broker import build_broker


class ApiComposition:
    @staticmethod
    def configure(
        app: FastAPI, settings: Settings, entry_providers: Sequence[Provider] = ()
    ) -> None:
        broker = build_broker(settings)
        WorkerTasks.register(broker)
        container = AppContainer.build(settings, broker, *entry_providers)
        previous_lifespan = app.router.lifespan_context

        @asynccontextmanager
        async def lifespan(
            app: FastAPI,
        ) -> AsyncIterator[
            Mapping[str, object]
        ]:  # allow-nested-def: callback замыкает контейнер и брокер этого приложения
            try:
                async with previous_lifespan(app) as state:
                    yield state or {}
            finally:
                try:
                    await container.close()
                finally:
                    await broker.shutdown()

        app.router.lifespan_context = lifespan
        setup_dishka(container, app)
