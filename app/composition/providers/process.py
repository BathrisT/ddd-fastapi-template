"""Процессный скоуп: то, что дорого создать и что не знает про арендатора.

Живёт до рестарта. Состояние арендатора здесь держать нельзя — иначе первый
пришедший определит объект для всех остальных, молча. Файл защищает от скоупа,
собранного дважды и по-разному: в `lifespan` и самодельно в модуле брокера.

Правило целиком — docs/rules/композиция-и-скоупы.md
"""

from collections.abc import AsyncIterator

import httpx
from dishka import Provider, Scope, from_context, provide
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.application.ports.key_guard import KeyGuard
from app.application.ports.repositories.welcome_attempt_repo import WelcomeAttemptRepo
from app.application.ports.services.ai_service import AiService
from app.application.services.caller_resolver import CallerResolver
from app.config import Settings
from app.infrastructure.crypto.token_cipher import TokenCipher
from app.infrastructure.db.autonomous_engine import AutonomousEngine
from app.infrastructure.db.autonomous_session import AutonomousSession
from app.infrastructure.db.repositories.welcome_attempt_repo import SqlWelcomeAttemptRepo
from app.infrastructure.redis.key_guard import RedisKeyGuard
from app.infrastructure.services.openai_service import OpenAiService


class ProcessProvider(Provider):
    scope = Scope.APP

    # Настройки приходят снаружи: композиция не лезет за глобальным
    # состоянием, а точка входа и так их уже читает
    settings = from_context(provides=Settings, scope=Scope.APP)

    @provide
    async def engine(self, settings: Settings) -> AsyncIterator[AsyncEngine]:
        engine = create_async_engine(
            settings.database.url,
            pool_size=settings.database.pool_size,
            max_overflow=settings.database.max_overflow,
            pool_recycle=settings.database.pool_recycle,
            pool_pre_ping=True,
        )
        yield engine
        await engine.dispose()

    @provide
    def session_factory(self, engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
        """`expire_on_commit=False`: с `True` обращение к атрибуту после
        коммита дёргает ленивую подгрузку, а в async это `MissingGreenlet`.
        `autoflush=False`: иначе висящая вставка уезжает внутри следующего
        запроса, и `IntegrityError` летит мимо сделавшего её репозитория.
        """
        return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)

    @provide
    def autonomous(self, engine: AsyncEngine) -> AutonomousSession:
        """Короткие транзакции, которые обязаны пережить сессию сценария.

        Процессная: внутри свой engine на NullPool, состояния арендатора не
        держит.
        """
        autonomous_engine = AutonomousEngine.for_(engine)
        factory = async_sessionmaker(autonomous_engine, expire_on_commit=False)
        return AutonomousSession(factory)

    @provide
    async def http(self) -> AsyncIterator[httpx.AsyncClient]:
        """Один пул на процесс.

        Процессный ровно пока не знает про арендатора: `base_url` тут не
        задаётся, адрес и токен живут в привходовой обёртке.
        """
        async with httpx.AsyncClient() as client:
            yield client

    @provide
    async def redis(self, settings: Settings) -> AsyncIterator[Redis]:
        """Тоже пул, и тоже один.

        `Redis.from_url` по месту вызова — это незакрытый пул на каждый
        запрос; в процессном скоупе вопрос «закрывать ли» не возникает.
        """
        client: Redis = Redis.from_url(settings.redis.url, decode_responses=True)
        yield client
        await client.aclose()

    # Журнал процессный, а не привходовой: своя короткая транзакция на
    # своём engine, от сессии сценария не зависит вовсе.
    journal = provide(SqlWelcomeAttemptRepo, provides=WelcomeAttemptRepo)

    @provide
    def caller_resolver(self, settings: Settings) -> CallerResolver:
        return CallerResolver(settings.app.api_key)

    @provide
    def cipher(self, settings: Settings) -> TokenCipher:
        return TokenCipher(settings.app.fernet_key)

    @provide
    async def ai(self, settings: Settings) -> AsyncIterator[AiService]:
        """Свой HTTP-клиент внутри — значит, его надо закрыть (см. сервис)."""
        service = OpenAiService(settings.llm)
        yield service
        await service.aclose()

    guard = provide(RedisKeyGuard, provides=KeyGuard)
