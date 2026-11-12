"""Готовые графы воркера и планировщика; точки входа передают только настройки."""

from dishka.integrations.taskiq import setup_dishka
from taskiq import AsyncBroker, TaskiqEvents, TaskiqScheduler, TaskiqState

from app.composition.container import AppContainer
from app.composition.schedule_source import AppScheduleSource
from app.composition.worker_tasks import WorkerTasks
from app.config import Settings
from app.infrastructure.worker.broker import build_broker


class QueueComposition:
    @staticmethod
    def worker(settings: Settings) -> AsyncBroker:
        broker = build_broker(settings)
        container = AppContainer.build(settings, broker)
        WorkerTasks.register(broker)
        setup_dishka(container, broker)

        @broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
        async def close_container(
            _: TaskiqState,
        ) -> None:  # allow-nested-def: shutdown callback замыкает контейнер этого воркера
            await container.close()

        return broker

    @staticmethod
    def scheduler(settings: Settings) -> TaskiqScheduler:
        broker = build_broker(settings)
        WorkerTasks.register(broker)
        return TaskiqScheduler(broker=broker, sources=[AppScheduleSource()])
