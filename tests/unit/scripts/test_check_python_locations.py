"""Python-файлы разрешены только в явно перечисленных каталогах."""

import subprocess

import pytest

from tests.unit.scripts.conftest import Repo


@pytest.fixture(autouse=True)
def initialize_git(repo: Repo) -> None:
    subprocess.run(
        ["git", "-C", str(repo.root), "init", "--quiet"], check=True, capture_output=True
    )


def prepare(repo: Repo, extra: str = "") -> None:
    repo.mkdir("tests")
    repo.mkdir("migrations")
    repo.pyproject(
        "[tool.python_locations]\n"
        f'allowed_directories = ["app", "scripts", "tests", "migrations"{extra}]\n'
    )


@pytest.mark.parametrize(
    "path", ["main.py", "tools/run.py", "scripts_extra/run.py", "app_extra/run.py"]
)
def test_unlisted_directory_is_rejected(repo: Repo, path: str) -> None:
    prepare(repo)
    repo.write(path)

    result = repo.run("check_python_locations")

    assert result.code == 1
    assert result.mentions(path)


def test_declared_directories_pass(repo: Repo) -> None:
    prepare(repo)
    for path in ("app/domain/models/a.py", "scripts/a.py", "tests/a.py", "migrations/a.py"):
        repo.write(path)

    result = repo.run("check_python_locations")

    assert result.code == 0, result.output


def test_explicit_extra_directory_passes(repo: Repo) -> None:
    prepare(repo, ', "tools/codegen"')
    repo.write("tools/codegen/run.py")

    assert repo.run("check_python_locations").code == 0


def test_gitignore_cannot_exempt_non_dot_directory(repo: Repo) -> None:
    prepare(repo)
    repo.write(".gitignore", "generated/\n")
    repo.write("generated/model.py")

    assert repo.run("check_python_locations").code == 1


@pytest.mark.parametrize(
    "path", [".cache/a.py", "tools/.hidden/a.py", ".venv/a.py", "app/.local/a.py"]
)
def test_dot_directories_are_automatically_exempt(repo: Repo, path: str) -> None:
    prepare(repo)
    repo.write(path)

    assert repo.run("check_python_locations").code == 0


@pytest.mark.parametrize(
    "directory", [".", "..", "../outside", "/absolute", "app/../tools", "app/*", "app\\models"]
)
def test_unsafe_directory_setting_is_rejected(repo: Repo, directory: str) -> None:
    repo.pyproject(
        f'[tool.python_locations]\nallowed_directories = ["{directory.replace(chr(92), chr(92) * 2)}"]\n'
    )

    result = repo.run("check_python_locations")

    assert result.code != 0
    assert result.mentions("allowed_directories")


def test_missing_setting_is_rejected(repo: Repo) -> None:
    result = repo.run("check_python_locations")

    assert result.code != 0
    assert result.mentions("allowed_directories")
