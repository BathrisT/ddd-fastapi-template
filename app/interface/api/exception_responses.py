"""Доменный отказ → HTTP-код.

Общий обработчик логирует непредвиденные ошибки и отдаёт безопасный HTTP 500.
"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from loguru import logger

from app.domain.exceptions import (
    AuthError,
    ConflictError,
    DomainError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)


def register_exception_responses(app: FastAPI) -> None:
    @app.exception_handler(NotFoundError)
    async def respond_not_found(
        _: Request, exc: NotFoundError
    ) -> JSONResponse:  # allow-nested-def: FastAPI регистрирует обработчик в переданном приложении
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(ConflictError)
    async def respond_conflict(
        _: Request, exc: ConflictError
    ) -> JSONResponse:  # allow-nested-def: FastAPI регистрирует обработчик в переданном приложении
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    # 400, а НЕ 422: 422 у FastAPI занят отказом схемы, и тело там другой
    # формы — `detail` списком объектов. Один код с двумя схемами уронил бы
    # клиента, читающего `detail[0].msg`, ровно там, где сервер объяснил
    # причину. Достижимо на шаблонной ручке: `{"name": "   "}`.
    @app.exception_handler(ValidationError)
    async def respond_validation_error(
        _: Request, exc: ValidationError
    ) -> JSONResponse:  # allow-nested-def: FastAPI регистрирует обработчик в переданном приложении
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(ForbiddenError)
    async def respond_forbidden(
        _: Request, exc: ForbiddenError
    ) -> JSONResponse:  # allow-nested-def: FastAPI регистрирует обработчик в переданном приложении
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @app.exception_handler(AuthError)
    async def respond_auth_error(
        _: Request, exc: AuthError
    ) -> JSONResponse:  # allow-nested-def: FastAPI регистрирует обработчик в переданном приложении
        return JSONResponse(status_code=401, content={"detail": str(exc)})

    # Базовый доменный отказ — последним из доменных: FastAPI выбирает
    # обработчик по точному типу, но наследники без своей строки попадут сюда.
    @app.exception_handler(DomainError)
    async def respond_domain_error(
        _: Request, exc: DomainError
    ) -> JSONResponse:  # allow-nested-def: FastAPI регистрирует обработчик в переданном приложении
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(Exception)
    async def respond_internal_error(
        request: Request, exc: Exception
    ) -> JSONResponse:  # allow-nested-def: FastAPI регистрирует обработчик в переданном приложении
        logger.exception("Unhandled error on {} {}", request.method, request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})
