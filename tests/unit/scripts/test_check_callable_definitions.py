"""Вложенные функции требуют причины; lambda допустима только в аргументах вызова."""

import pytest

from tests.unit.scripts.conftest import Repo


@pytest.mark.parametrize(
    "source",
    [
        "callback = lambda value: value\n",
        "owner.callback = lambda value: value\n",
        "callbacks['x'] = lambda value: value\n",
        "callbacks = [lambda value: value]\n",
        "def build():\n    return lambda value: value\n",
        "def handle(callback=lambda value: value): pass\n",
        "(callback := lambda value: value)\n",
    ],
)
def test_stored_lambda_is_rejected(repo: Repo, source: str) -> None:
    repo.write("app/sample.py", source)

    result = repo.run("check_callable_definitions")

    assert result.code == 1
    assert result.mentions("lambda")


@pytest.mark.parametrize(
    "source",
    [
        "result = map(lambda value: value ** 2, values)\n",
        "result = sorted(values, key=lambda value: value.name)\n",
        "result = list(map(lambda value: value ** 2, values))\n",
    ],
)
def test_inline_callback_is_allowed(repo: Repo, source: str) -> None:
    repo.write("app/sample.py", source)

    assert repo.run("check_callable_definitions").code == 0


@pytest.mark.parametrize("prefix", ["def", "async def"])
def test_nested_function_needs_a_reason(repo: Repo, prefix: str) -> None:
    repo.write("app/sample.py", f"def outer():\n    {prefix} inner():\n        pass\n")

    result = repo.run("check_callable_definitions")

    assert result.code == 1
    assert result.mentions("allow-nested-def")


@pytest.mark.parametrize("reason", ["", "   "])
def test_empty_ignore_does_not_allow_nested_function(repo: Repo, reason: str) -> None:
    repo.write(
        "app/sample.py",
        f"def outer():\n    def inner():  # allow-nested-def: {reason}\n        pass\n",
    )

    assert repo.run("check_callable_definitions").code == 1


def test_reason_on_multiline_signature_is_allowed(repo: Repo) -> None:
    repo.write(
        "app/sample.py",
        "def outer(resource):\n"
        "    def close(\n        value: str,\n"
        "    ):  # allow-nested-def: callback captures the owned resource\n"
        "        resource.close()\n",
    )

    assert repo.run("check_callable_definitions").code == 0


def test_marker_inside_string_is_not_an_ignore(repo: Repo) -> None:
    repo.write(
        "app/sample.py",
        "def outer():\n    def inner():\n" "        text = '# allow-nested-def: pretend reason'\n",
    )

    assert repo.run("check_callable_definitions").code == 1


def test_regular_class_methods_are_allowed(repo: Repo) -> None:
    repo.write("app/sample.py", "class Service:\n    def run(self): pass\n")

    assert repo.run("check_callable_definitions").code == 0


def test_tests_are_out_of_scope(repo: Repo) -> None:
    repo.write(
        "tests/test_sample.py", "f = lambda value: value\ndef outer():\n    def inner(): pass\n"
    )

    assert repo.run("check_callable_definitions").code == 0
