"""Фасад открывает отдельную сессию фабрикой и закрывает её при любом исходе."""

import pytest

from app.domain.exceptions import ValidationError
from app.infrastructure.db.autonomous_session import AutonomousSession


class Session:
    def __init__(self) -> None:
        self.closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.closed = True


class SessionFactory:
    def __init__(self) -> None:
        self.created: list[Session] = []

    def __call__(self):
        session = Session()
        self.created.append(session)
        return session


async def test_each_open_uses_a_separate_session_and_closes_it() -> None:
    factory = SessionFactory()
    autonomous = AutonomousSession(factory)

    async with autonomous.open() as first:
        assert first is factory.created[0]
        assert not first.closed
    async with autonomous.open() as second:
        assert second is factory.created[1]
        assert not second.closed

    assert first is not second
    assert first.closed
    assert second.closed


async def test_failed_operation_still_closes_the_session() -> None:
    factory = SessionFactory()
    autonomous = AutonomousSession(factory)

    with pytest.raises(ValidationError, match="operation failed"):
        async with autonomous.open():
            raise ValidationError("operation failed")

    assert factory.created[0].closed
