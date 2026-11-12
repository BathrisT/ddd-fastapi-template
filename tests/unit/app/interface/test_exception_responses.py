"""Бизнес-отказ остаётся 400, техническая ошибка общей базы остаётся 500."""

import httpx
import pytest
from fastapi import FastAPI

from app.domain.exceptions import ValidationError
from app.infrastructure.exceptions import EmptyModelResponseError
from app.interface.api.exception_responses import register_exception_responses


@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [
        (ValidationError("bad name"), 400, "bad name"),
        (EmptyModelResponseError("private upstream response"), 500, "Internal server error"),
    ],
)
async def test_project_error_mapping(error: Exception, status: int, detail: str) -> None:
    app = FastAPI()
    register_exception_responses(app)

    @app.get("/failure")
    async def failure() -> None:
        raise error

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/failure")

    assert response.status_code == status
    assert response.json() == {"detail": detail}
