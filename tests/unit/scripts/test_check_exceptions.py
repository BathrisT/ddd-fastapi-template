"""Политика исключений проверяется запуском сторожа на небольших проектах."""

import pytest

from tests.unit.scripts.conftest import Repo


def prepare(repo: Repo) -> None:
    repo.write(
        "app/domain/exceptions/__init__.py",
        "class BaseDomainException(Exception): ...\n"
        "class DomainError(BaseDomainException): ...\n",
    )


@pytest.mark.parametrize("layer", ["domain", "application", "infrastructure", "interface"])
@pytest.mark.parametrize("name", ["Exception", "BaseException", "RuntimeError"])
@pytest.mark.parametrize("expression", ["{name}", "{name}('failure')"])
def test_generic_raises_are_rejected(repo: Repo, layer: str, name: str, expression: str) -> None:
    prepare(repo)
    repo.write(f"app/{layer}/service.py", f"raise {expression.format(name=name)}\n")

    result = repo.run("check_exceptions")

    assert result.code == 1
    assert result.mentions(f"app/{layer}/service.py:1:")


@pytest.mark.parametrize("path", ["scripts/example.py", "migrations/a.py"])
def test_generic_raises_outside_app_are_rejected(repo: Repo, path: str) -> None:
    prepare(repo)
    repo.write(path, "from builtins import RuntimeError as Failure\nraise Failure('bad')\n")

    result = repo.run("check_exceptions")

    assert result.code == 1
    assert result.mentions(f"{path}:2:")


def test_test_code_is_out_of_scope(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "tests/test_sample.py",
        "raise Exception('fake failure')\nraise RuntimeError('fake failure')\n",
    )

    assert repo.run("check_exceptions").code == 0


@pytest.mark.parametrize("layer", ["domain", "application", "infrastructure"])
@pytest.mark.parametrize(
    "expression", ["ThirdPartyError('bad')", "UnknownError", "error", "factory()"]
)
def test_unproven_raise_in_protected_layers_is_rejected(
    repo: Repo, layer: str, expression: str
) -> None:
    prepare(repo)
    repo.write(f"app/{layer}/service.py", f"raise {expression}\n")

    result = repo.run("check_exceptions")

    assert result.code == 1
    assert result.mentions("BaseDomainException")


def test_relative_import_reexport_alias_and_indirect_inheritance_pass(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/infrastructure/exceptions/failure.py",
        "from app.domain.exceptions import BaseDomainException as Base\n"
        "class ServiceError(Base): ...\nclass EmptyResponseError(ServiceError): ...\n",
    )
    repo.write(
        "app/infrastructure/exceptions/__init__.py",
        "from .failure import EmptyResponseError as Failure\n",
    )
    repo.write(
        "app/infrastructure/service.py",
        "from . import exceptions as errors\n"
        "from .exceptions import Failure as Failed\n"
        "def call():\n"
        "    try:\n        raise errors.Failure('empty')\n"
        "    except Failed as exc:\n        raise Failed('retry') from exc\n",
    )

    result = repo.run("check_exceptions")

    assert result.code == 0, result.output


def test_bare_raise_and_exception_handler_pass(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/application/service.py",
        "try:\n    call()\nexcept Exception:\n    record()\n    raise\n",
    )

    result = repo.run("check_exceptions")

    assert result.code == 0, result.output


@pytest.mark.parametrize(
    "layer", ["domain", "application", "infrastructure", "interface", "composition"]
)
@pytest.mark.parametrize("base", ["Exception", "ValueError", "BaseDomainException"])
def test_exception_definitions_outside_layer_exceptions_are_rejected(
    repo: Repo, layer: str, base: str
) -> None:
    prepare(repo)
    repo.write(
        f"app/{layer}/services/failure.py",
        "from app.domain.exceptions import BaseDomainException\n" f"class Failure({base}): ...\n",
    )

    result = repo.run("check_exceptions")

    assert result.code == 1
    assert result.mentions(f"{layer}/exceptions/")


def test_nested_exceptions_folder_is_not_layer_folder(repo: Repo) -> None:
    prepare(repo)
    repo.write("app/domain/models/exceptions/failure.py", "class Failure(Exception): ...\n")

    result = repo.run("check_exceptions")

    assert result.code == 1
    assert result.mentions("domain/exceptions/")


def test_same_named_unrelated_class_does_not_pass(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/domain/exceptions/good.py",
        "from . import DomainError\nclass Failure(DomainError): ...\n",
    )
    repo.write("app/application/service.py", "class Failure: ...\nraise Failure()\n")

    result = repo.run("check_exceptions")

    assert result.code == 1


def test_fake_base_with_requested_name_does_not_pass(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/infrastructure/exceptions/fake.py",
        "class BaseDomainException(Exception): ...\nclass Failure(BaseDomainException): ...\n",
    )
    repo.write(
        "app/infrastructure/service.py",
        "from .exceptions.fake import Failure\nraise Failure()\n",
    )

    result = repo.run("check_exceptions")

    assert result.code == 1


def test_foreign_exception_subclass_is_detected(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/infrastructure/service.py",
        "from sqlalchemy.exc import IntegrityError as External\nclass Failure(External): ...\n",
    )

    result = repo.run("check_exceptions")

    assert result.code == 1
    assert result.mentions("infrastructure/exceptions/")


@pytest.mark.parametrize("statement", ["raise builtins.RuntimeError()", "raise Failure()"])
def test_builtin_module_and_class_alias_are_rejected(repo: Repo, statement: str) -> None:
    prepare(repo)
    repo.write(
        "app/interface/service.py",
        f"import builtins\nFailure = builtins.Exception\n{statement}\n",
    )

    result = repo.run("check_exceptions")

    assert result.code == 1


@pytest.mark.parametrize("name", ["Exception", "BaseException", "RuntimeError"])
def test_generic_exception_instance_is_rejected(repo: Repo, name: str) -> None:
    prepare(repo)
    repo.write("app/interface/service.py", f"failure = {name}('bad')\nraise failure\n")

    result = repo.run("check_exceptions")

    assert result.code == 1


def test_known_project_exception_instance_passes(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/application/service.py",
        "from app.domain.exceptions import DomainError\nfailure = DomainError('bad')\nraise failure\n",
    )

    result = repo.run("check_exceptions")

    assert result.code == 0, result.output


@pytest.mark.parametrize("layer", ["interface", "application"])
def test_later_rebinding_cannot_hide_generic_raise(repo: Repo, layer: str) -> None:
    prepare(repo)
    repo.write(
        f"app/{layer}/service.py",
        "from app.domain.exceptions import DomainError\n"
        "Alias = Exception\nraise Alias('bad')\nAlias = DomainError\n",
    )

    result = repo.run("check_exceptions")

    assert result.code == 1


def test_extra_allowed_directory_is_checked_for_generic_raises(repo: Repo) -> None:
    prepare(repo)
    repo.pyproject('[tool.python_locations]\nallowed_directories = ["app", "tools"]\n')
    repo.write("tools/run.py", "raise RuntimeError('bad')\n")

    result = repo.run("check_exceptions")

    assert result.code == 1
    assert result.mentions("tools/run.py:1:")


@pytest.mark.parametrize(
    "binding",
    [
        "with manager() as DomainError:\n    raise DomainError\n",
        "match value:\n    case DomainError:\n        raise DomainError\n",
    ],
)
def test_context_or_pattern_binding_cannot_reuse_imported_type(repo: Repo, binding: str) -> None:
    prepare(repo)
    repo.write(
        "app/application/service.py", "from app.domain.exceptions import DomainError\n" + binding
    )

    assert repo.run("check_exceptions").code == 1


def test_redefined_class_does_not_hide_exception_definition(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/application/services/service.py",
        "class Failure(Exception): ...\nclass Failure: ...\n",
    )

    result = repo.run("check_exceptions")

    assert result.code == 1
    assert result.mentions("application/exceptions/")


def test_missing_base_is_not_a_green_empty_scan(repo: Repo) -> None:
    result = repo.run("check_exceptions")

    assert result.code != 0
    assert result.mentions("BaseDomainException")


def test_syntax_error_is_reported(repo: Repo) -> None:
    prepare(repo)
    repo.write("app/domain/broken.py", "class Broken(\n")

    result = repo.run("check_exceptions")

    assert result.code != 0
    assert result.mentions("app/domain/broken.py")


@pytest.mark.parametrize("layer", ["domain", "application", "infrastructure"])
def test_layer_root_python_modules_are_rejected(repo: Repo, layer: str) -> None:
    repo.write(f"app/{layer}/__init__.py")
    repo.write(f"app/{layer}/misplaced.py", "class Service: ...\n")

    result = repo.run("check_layer_folders")

    assert result.code == 1
    assert result.mentions(f"app/{layer}/misplaced.py")


def test_layer_initializers_and_nested_modules_pass(repo: Repo) -> None:
    for layer in ("domain", "application", "infrastructure"):
        repo.write(f"app/{layer}/__init__.py")
        repo.write(f"app/{layer}/exceptions/failure.py", "class Failure(Exception): ...\n")

    result = repo.run("check_layer_folders")

    assert result.code == 0, result.output
