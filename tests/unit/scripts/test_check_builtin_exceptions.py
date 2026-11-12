"""Встроенные ошибки с конкретным смыслом разрешены рядом с доменными."""

import pytest

from tests.unit.scripts.conftest import Repo
from tests.unit.scripts.test_check_exceptions import prepare


@pytest.mark.parametrize("layer", ["domain", "application", "infrastructure"])
@pytest.mark.parametrize(
    "name",
    [
        "ValueError",
        "TypeError",
        "KeyError",
        "FileNotFoundError",
        "TimeoutError",
        "NotImplementedError",
    ],
)
def test_builtin_exception_is_allowed(repo: Repo, layer: str, name: str) -> None:
    prepare(repo)
    repo.write(f"app/{layer}/services/sample.py", f"raise {name}('bad')\n")

    result = repo.run("check_exceptions")

    assert result.code == 0, result.output


@pytest.mark.parametrize(
    "body",
    [
        "from builtins import ValueError as Error\nraise Error('bad')\n",
        "import builtins as errors\nraise errors.TypeError('bad')\n",
        "failure = KeyError('bad')\nraise failure\n",
    ],
)
def test_builtin_alias_and_instance_are_allowed(repo: Repo, body: str) -> None:
    prepare(repo)
    repo.write("app/application/services/sample.py", body)

    result = repo.run("check_exceptions")

    assert result.code == 0, result.output


@pytest.mark.parametrize("name", ["SystemExit", "KeyboardInterrupt", "GeneratorExit"])
def test_process_control_exception_is_not_a_regular_error(repo: Repo, name: str) -> None:
    prepare(repo)
    repo.write("app/application/services/sample.py", f"raise {name}\n")

    assert repo.run("check_exceptions").code == 1


def test_third_party_error_named_like_builtin_is_not_allowed(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/application/services/sample.py",
        "from vendor import ValueError\nraise ValueError('bad')\n",
    )

    assert repo.run("check_exceptions").code == 1
