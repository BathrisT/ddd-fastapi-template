"""Короткая транзакция вне сессии сценария — фасад автономной записи.

Есть записи, обязанные пережить судьбу вызывающего: журнал доставки и выданный
извне идентификатор. В чужую сессию их нельзя в обе стороны — после её
`commit()` запись умрёт незакоммиченной, а свой `commit()` там зафиксирует
заодно всё, что сценарий фиксировать не собирался.

Engine отдельный (NullPool): второе соединение из основного пула на всплеске
ждало бы тех, кто его и держит. Для новой автономной записи это единственная
дверь, охраняет `scripts/check_db_access.py`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


class AutonomousSession:
    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = factory

    @asynccontextmanager
    async def open(self) -> AsyncIterator[AsyncSession]:
        """Сессия на одну короткую операцию. Коммитит вызывающий репозиторий."""
        async with self._factory() as session:
            yield session
