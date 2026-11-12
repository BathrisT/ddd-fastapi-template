"""Subprocess contracts for composition construction and instance provenance."""

import pytest

from tests.unit.scripts.conftest import Repo

GUARD = "check_service_construction"


def prepare(repo: Repo, registration: str = "service = provide(Service)") -> None:
    repo.write("app/services.py", "class Service: pass\nclass Other: pass\n")
    repo.write(
        "app/composition/root.py",
        "from dishka import provide, provide_all, alias, from_context\n"
        "from app.services import Service, Other\n" + registration,
    )


@pytest.mark.parametrize(
    "body", ["Service()", "def run():\n    Service()", "Alias = Service\nAlias()"]
)
def test_composed_own_constructor_is_rejected(repo: Repo, body: str) -> None:
    prepare(repo)
    repo.write("app/use.py", "from app.services import Service\n" + body)
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC001" in result.output
    assert "app/use.py:" in result.output


@pytest.mark.parametrize(
    "registration",
    [
        "service = provide_all(Service, Other)",
        "service = alias(Service, provides=Other)",
        "service = from_context(provides=Service)",
        "@provide\ndef service() -> Service:\n    return Service()",
        "from collections.abc import Iterator\n@provide\ndef service() -> Iterator[Service]:\n    yield Service()",
        "def compose():\n    return Service()",
    ],
)
def test_registration_forms(repo: Repo, registration: str) -> None:
    prepare(repo, registration)
    repo.write("app/use.py", "from app.services import Service\nService()")
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC001" in result.output


@pytest.mark.parametrize(
    "statement",
    [
        "consume(service)",
        "consume(value=service)",
        "other.accept(service)",
        "alias = service\nconsume(alias)",
        "consume(*[service])",
        "consume(**{'x': service})",
        "values = {}\nvalues['x'] = service\nconsume(values['x'])",
        "alias = None\nif flag:\n    alias = service\nconsume(alias)",
        "consume({'nested': [(service,)]})",
        "consume({service})",
    ],
)
def test_service_arguments_are_rejected(repo: Repo, statement: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        + "\n".join("    " + line for line in statement.splitlines()),
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_class_objects_receiver_and_data_results_are_allowed(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        """
        from app.services import Service
        def run(service: Service):
            service.save('data')
            consume(service.load())
            consume(Service)
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 0, result.output


def test_canonical_identity_reexports_and_relative_imports(repo: Repo) -> None:
    prepare(repo)
    repo.write("app/export.py", "from .services import Service as Public")
    repo.write("app/other.py", "class Service: pass")
    repo.write(
        "app/use.py",
        "from app.export import Public\nfrom app.other import Service\nService()\nPublic()",
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "app/use.py:4:" in result.output
    assert "app/use.py:3:" not in result.output


def test_fields_are_followed_across_methods(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        """
        from app.services import Service
        class Consumer:
            def __init__(self, service: Service):
                self._service = service
            def run(self):
                consume(self._service)
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_external_explicit_local_instance_is_not_injected(repo: Repo) -> None:
    prepare(repo, "from httpx import AsyncClient\nclient = provide(AsyncClient)")
    repo.write(
        "app/use.py",
        """
        from httpx import AsyncClient
        class Adapter:
            def __init__(self):
                self._http = AsyncClient()
            def run(self):
                consume(self._http)
        def local() -> AsyncClient:
            return AsyncClient()
        consume(local())
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 0, result.output


def test_typed_external_injected_instance_is_rejected(repo: Repo) -> None:
    prepare(repo, "from httpx import AsyncClient\nclient = provide(AsyncClient)")
    repo.write(
        "app/use.py",
        "from httpx import AsyncClient\ndef run(client: AsyncClient):\n    consume(client)",
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


@pytest.mark.parametrize(
    "config",
    [
        '[tool.composition]\ncomposition_roots = ["missing"]',
        "[tool.composition]\ncomposition_roots = []",
        '[tool.composition]\ncomposition_roots = "app/composition"',
    ],
)
def test_invalid_roots_fail_visibly(repo: Repo, config: str) -> None:
    prepare(repo)
    repo.pyproject(config)
    result = repo.run(GUARD)
    assert result.code == 2, result.output
    assert "composition_roots" in result.output


def test_malformed_python_fails_visibly(repo: Repo) -> None:
    prepare(repo)
    repo.write("app/broken.py", "def broken(")
    result = repo.run(GUARD)
    assert result.code == 2, result.output
    assert "app/broken.py" in result.output
