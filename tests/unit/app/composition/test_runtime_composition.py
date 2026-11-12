"""Сборка подключает задачи и закрывает контейнер до брокера без внешних служб."""

from collections.abc import Iterator
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass

import pytest
from dishka import Provider, Scope, make_async_container, provide
from fastapi import APIRouter, FastAPI
from taskiq import InMemoryBroker

from app.composition.api import ApiComposition
from app.composition.queue import QueueComposition
from app.config import App, Database, Settings
from app.domain.exceptions import ValidationError
from app.interface.worker.schedule import SCHEDULE


@dataclass
class Resource:
    name: str = "opened"


class ResourceProvider(Provider):
    def __init__(self, events: list[str]) -> None:
        super().__init__()
        self.events = events

    @provide(scope=Scope.APP)
    def resource(self) -> Iterator[Resource]:
        try:
            yield Resource()
        finally:
            self.events.append("container closed")


class Broker(InMemoryBroker):
    def __init__(self, events: list[str]) -> None:
        super().__init__()
        self.events = events

    async def shutdown(self) -> None:
        await super().shutdown()
        self.events.append("broker closed")


@pytest.fixture
def settings() -> Settings:
    return Settings(app=App(fernet_key=""), database=Database(password=""))


@pytest.mark.parametrize("failed_operation", [False, True])
async def test_http_lifespan_closes_container_before_broker(
    monkeypatch, settings, failed_operation
) -> None:
    events: list[str] = []
    container = make_async_container(ResourceProvider(events))
    broker = Broker(events)
    monkeypatch.setattr("app.composition.api.build_broker", lambda _: broker)
    monkeypatch.setattr("app.composition.api.AppContainer.build", lambda *args: container)
    app = FastAPI()
    ApiComposition.configure(app, settings)

    expected = pytest.raises(ValidationError) if failed_operation else nullcontext()
    with expected:
        async with app.router.lifespan_context(app):
            await container.get(Resource)
            if failed_operation:
                raise ValidationError("operation failed")

    assert events == ["container closed", "broker closed"]


async def test_worker_registers_tasks_and_closes_its_container(monkeypatch, settings) -> None:
    events: list[str] = []
    container = make_async_container(ResourceProvider(events))
    broker = Broker(events)
    monkeypatch.setattr("app.composition.queue.build_broker", lambda _: broker)
    monkeypatch.setattr("app.composition.queue.AppContainer.build", lambda *args: container)

    ready = QueueComposition.worker(settings)
    await container.get(Resource)
    await ready.shutdown()

    assert all(ready.find_task(item.handler.__name__) is not None for item in SCHEDULE)
    assert events == ["container closed", "broker closed"]


async def test_http_composition_preserves_router_lifespan_and_state(monkeypatch, settings) -> None:
    events: list[str] = []
    container = make_async_container(ResourceProvider(events))
    broker = Broker(events)
    monkeypatch.setattr("app.composition.api.build_broker", lambda _: broker)
    monkeypatch.setattr("app.composition.api.AppContainer.build", lambda *args: container)
    marker = object()

    @asynccontextmanager
    async def router_lifespan(app):
        events.append("router opened")
        try:
            yield {"router_resource": marker}
        finally:
            events.append("router closed")

    app = FastAPI()
    app.include_router(APIRouter(lifespan=router_lifespan))
    ApiComposition.configure(app, settings)

    async with app.router.lifespan_context(app) as state:
        assert state == {"router_resource": marker}
        await container.get(Resource)

    assert events == ["router opened", "router closed", "container closed", "broker closed"]


async def test_scheduler_sources_refer_to_registered_tasks(monkeypatch, settings) -> None:
    broker = Broker([])
    monkeypatch.setattr("app.composition.queue.build_broker", lambda _: broker)

    scheduler = QueueComposition.scheduler(settings)
    scheduled = [task for source in scheduler.sources for task in await source.get_schedules()]
    await broker.shutdown()

    assert {task.task_name for task in scheduled} == {item.handler.__name__ for item in SCHEDULE}
    assert all(broker.find_task(task.task_name) is not None for task in scheduled)
