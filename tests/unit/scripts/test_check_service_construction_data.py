"""Data exemptions remain data even when a provider registers them."""

import pytest

from tests.unit.scripts.conftest import Repo
from tests.unit.scripts.test_check_service_construction import GUARD, prepare


@pytest.mark.parametrize(
    "definition",
    [
        "from dataclasses import dataclass as dc\n@dc\nclass Data: pass",
        "from pydantic import BaseModel as Model\nclass Data(Model): pass",
        "from pydantic_settings import BaseSettings\nclass Data(BaseSettings): pass",
        "from sqlalchemy.orm import DeclarativeBase\nclass Data(DeclarativeBase): pass",
        "from sqlalchemy.orm import declarative_base\nBase = declarative_base()\nclass Data(Base): pass",
        "from enum import Enum\nclass Data(Enum): pass",
        "from typing import NamedTuple\nclass Data(NamedTuple): pass",
        "from typing import TypedDict\nclass Data(TypedDict): pass",
        "from app.domain.exceptions.base import BaseDomainException\nclass Data(BaseDomainException): pass",
        "class Data(str): pass",
    ],
)
def test_registered_data_and_descendants_are_exempt(repo: Repo, definition: str) -> None:
    prepare(repo, "from app.data import Data, Child\nx = provide_all(Data, Child)")
    repo.write("app/domain/exceptions/base.py", "class BaseDomainException(Exception): pass")
    repo.write("app/data.py", definition + "\nclass Child(Data): pass")
    repo.write(
        "app/use.py",
        """
        from app.data import Data, Child
        from dishka import FromDishka
        def route(current_user: FromDishka[Child]):
            consume(current_user)
        consume(Data())
        consume(Child())
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 0, result.output


def test_unrelated_decorator_named_dataclass_is_not_an_exemption(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/services.py",
        "from unrelated import dataclass\n@dataclass\nclass Service: pass\nclass Other: pass",
    )
    repo.write("app/use.py", "from app.services import Service\nService()")
    result = repo.run(GUARD)
    assert result.code == 1, result.output


def test_unrelated_provide_does_not_register_a_type(repo: Repo) -> None:
    prepare(repo, "from unrelated import provide\nx = provide(Service)")
    repo.write("app/use.py", "from app.services import Service\nService()")
    result = repo.run(GUARD)
    assert result.code == 0, result.output


def test_typed_service_returns_are_tracked_without_tainting_data(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/services.py",
        """
        from dataclasses import dataclass
        @dataclass
        class Data: pass
        class Service:
            name: str
            def load(self) -> Data: ...
            def nested(self) -> 'Service': ...
        class Other: pass
    """,
    )
    repo.write(
        "app/use.py",
        """
        from app.services import Service
        def run(service: Service):
            consume(service.name)
            consume(service.load())
            consume(service.nested())
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "app/use.py:5:" in result.output
    assert "app/use.py:3:" not in result.output
    assert "app/use.py:4:" not in result.output


def test_entrypoint_call_into_composition_has_no_exception(repo: Repo) -> None:
    prepare(repo, "x = provide(Service)\ndef configure(service): pass")
    repo.write(
        "app/use.py",
        "from app.services import Service\nfrom app.composition.root import configure\ndef main(service: Service):\n    configure(service)",
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_unrelated_same_named_domain_exception_is_not_exempt(repo: Repo) -> None:
    prepare(repo)
    repo.write("app/domain/exceptions/base.py", "class BaseDomainException(Exception): pass")
    repo.write(
        "app/services.py",
        "class BaseDomainException(Exception): pass\nclass Service(BaseDomainException): pass\nclass Other: pass",
    )
    repo.write("app/use.py", "from app.services import Service\nService()")
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC001" in result.output


def test_registered_scalar_is_data(repo: Repo) -> None:
    prepare(repo, "value = from_context(provides=str)")
    repo.write("app/use.py", "def run(value: str):\n    consume(value)")
    result = repo.run(GUARD)
    assert result.code == 0, result.output
