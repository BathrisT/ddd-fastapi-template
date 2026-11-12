"""Regression cases for source identity, returned objects and container flow."""

import pytest

from tests.unit.scripts.conftest import Repo
from tests.unit.scripts.test_check_service_construction import GUARD, prepare


@pytest.mark.parametrize(
    "statement",
    [
        "box = {}\nalias = box\nalias['service'] = service\nconsume(box)",
        "values = (service, 'data')\nfirst, second = values\nconsume(first)",
        "box = {'s': service}\nconsume(box.get('s'))",
        "consume([value for value in [service]])",
        "class Holder: pass\nholder = Holder()\nholder.service = service\nconsume(holder.service)",
    ],
)
def test_container_and_other_object_provenance(repo: Repo, statement: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        + "\n".join("    " + line for line in statement.splitlines()),
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_container_data_sibling_is_not_a_service(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        """
        from app.services import Service
        def run(service: Service):
            values = {'service': service, 'data': 'ok'}
            consume(values['data'])
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 0, result.output


def test_factory_created_foreign_service_in_composition_is_injected(repo: Repo) -> None:
    prepare(
        repo,
        "from httpx import AsyncClient\nclient = provide(AsyncClient)\ndef ready() -> AsyncClient:\n    return AsyncClient()",
    )
    repo.write("app/use.py", "from app.composition.root import ready\nconsume(ready())")
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_exported_module_instance_alias_is_not_a_class_object(repo: Repo) -> None:
    prepare(repo, "instance = Service()")
    repo.write("app/use.py", "from app.composition.root import instance\nconsume(instance)")
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_provider_instance_registration_methods_are_recognized(repo: Repo) -> None:
    prepare(repo, "from dishka import Provider\nprovider = Provider()\nprovider.provide(Service)")
    repo.write("app/use.py", "from app.services import Service\nService()")
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC001" in result.output


def test_legacy_declarative_base_reexport_is_exempt(repo: Repo) -> None:
    prepare(repo, "from app.data import Data\ndata = provide(Data)")
    repo.write(
        "app/base.py", "from sqlalchemy.orm import declarative_base\nBase = declarative_base()"
    )
    repo.write("app/data.py", "from app.base import Base\nclass Data(Base): pass")
    repo.write("app/use.py", "from app.data import Data\nconsume(Data())")
    result = repo.run(GUARD)
    assert result.code == 0, result.output


def test_typed_helper_return_establishes_service_provenance(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py", "from app.services import Service\ndef get() -> Service: ...\nconsume(get())"
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_custom_source_root_and_composition_scope(repo: Repo) -> None:
    repo.pyproject(
        '[tool.code_layout]\nsource_root="src"\n[tool.composition]\ncomposition_roots=["src/wiring"]'
    )
    repo.write("src/service.py", "class Service: pass")
    repo.write("src/wiring/root.py", "from src.service import Service\nready = Service()")
    repo.write("src/entry.py", "from src.service import Service\nService()")
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "src/entry.py:2:" in result.output
    assert "src/wiring/root.py:" not in result.output


def test_container_alias_survives_branch_merge(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        """
        from app.services import Service
        def run(service: Service):
            box = {}
            alias = box
            if flag:
                other = 'data'
            alias['service'] = service
            consume(box)
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_branch_return_to_unknown_does_not_erase_service(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        """
        from app.services import Service
        def run(service: Service):
            value = service
            if flag:
                value = unknown()
            consume(value)
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_closure_keeps_captured_service(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        """
        from app.services import Service
        def run(service: Service):
            def inner():
                return service
            consume(inner())
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


@pytest.mark.parametrize("loop", ["for _ in values:", "while flag:"])
def test_loop_carried_service_is_not_lost(repo: Repo, loop: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        "    value = None\n    " + loop + "\n        consume(value)\n        value = service",
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_recursive_data_object_does_not_crash(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        """
        from dataclasses import dataclass
        @dataclass
        class Data: pass
        value = Data()
        value.self = value
        consume(value)
        if flag:
            value.name = 'data'
        consume(value)
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 0, result.output


def test_local_foreign_argument_retains_origin_through_own_holder(repo: Repo) -> None:
    prepare(repo, "from httpx import AsyncClient\nclient = provide(AsyncClient)")
    repo.write(
        "app/use.py",
        """
        from httpx import AsyncClient
        class Holder:
            def __init__(self, client: AsyncClient):
                self.client = client
        holder = Holder(AsyncClient())
        consume(holder.client)
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 0, result.output
