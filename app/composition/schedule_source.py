from taskiq.abc.schedule_source import ScheduleSource
from taskiq.scheduler.scheduled_task import ScheduledTask

from app.interface.worker.schedule import Schedule


class AppScheduleSource(ScheduleSource):
    async def get_schedules(self) -> list[ScheduledTask]:
        return Schedule.scheduled_tasks()
