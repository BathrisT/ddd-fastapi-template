"""Final review regressions: qualified imports and stable provenance joins."""

import pytest

from tests.unit.scripts.conftest import Repo
from tests.unit.scripts.test_check_service_construction import GUARD, prepare


@pytest.mark.parametrize(
    "statement",
    [
        "import app.services as m\nm.Service()",
        "import app.services\napp.services.Service()",
    ],
)
def test_qualified_module_constructor_uses_canonical_class(repo: Repo, statement: str) -> None:
    prepare(repo)
    repo.write("app/use.py", statement)
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC001" in result.output


@pytest.mark.parametrize(
    "statement",
    [
        "import app.composition.root as c\nconsume(c.instance)",
        "import app.composition.root\nconsume(app.composition.root.instance)",
    ],
)
def test_qualified_module_instance_retains_origin(repo: Repo, statement: str) -> None:
    prepare(repo, "instance = Service()")
    repo.write("app/use.py", statement)
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


@pytest.mark.parametrize("loop", ["for _ in values:", "while flag:"])
def test_loop_reaches_origin_after_three_iterations(repo: Repo, loop: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        "    a = None\n    b = None\n    "
        + loop
        + "\n        consume(a)\n        a = b\n        b = service",
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_fields_stabilize_independently_of_method_order(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        """
        from app.services import Service
        class Holder:
            def use(self):
                consume(self.a)
            def stage_a(self):
                self.a = self.b
            def stage_b(self):
                self.b = self.c
            def __init__(self, service: Service):
                self.c = service
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "app/use.py:4: SC002" in result.output


@pytest.mark.parametrize(
    "statement",
    [
        "payload = {service: 1}\nconsume(payload)",
        "payload = {service: value for value in [1]}\nconsume(payload)",
        "payload = {}\npayload[service] = 1\nconsume(payload)",
    ],
)
def test_dictionary_keys_carry_service_instances(repo: Repo, statement: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        + "\n".join("    " + line for line in statement.splitlines()),
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_dictionary_comprehension_visits_constructor_key(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\npayload = {Service(): value for value in [1]}",
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC001" in result.output


def test_known_data_dict_value_is_not_tainted_by_service_key(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        "    payload = {service: 1, 'data': 'ok'}\n    consume(payload['data'])",
    )
    result = repo.run(GUARD)
    assert result.code == 0, result.output


def test_lambda_body_retains_lexical_service_binding(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        "    getter = lambda: service\n    consume(getter())",
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_lambda_parameter_overrides_captured_name(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        "    getter = lambda service: service\n    consume(getter('data'))",
    )
    result = repo.run(GUARD)
    assert result.code == 0, result.output


@pytest.mark.parametrize(
    ("body", "rule"),
    [
        ("Service()", "SC001"),
        ("consume(service)", "SC002"),
    ],
)
def test_inline_lambda_source_calls_are_checked(repo: Repo, body: str, rule: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        f"    framework(callback=lambda: {body})",
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert rule in result.output


def test_unbounded_abstract_growth_fails_visibly(repo: Repo) -> None:
    prepare(repo)
    repo.write("app/use.py", "value = []\nwhile flag:\n    value = [value]")
    result = repo.run(GUARD)
    assert result.code == 2, result.output
    assert "SC003" in result.output
    assert "app/use.py" in result.output
    assert "Traceback" not in result.output


@pytest.mark.parametrize(
    "expression",
    [
        "(lambda saved=service: saved)()",
        "(lambda *, saved=service: saved)()",
    ],
)
def test_lambda_defaults_preserve_service_origin(repo: Repo, expression: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        f"    consume({expression})",
    )
    result = repo.run(GUARD)
    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_lambda_actual_argument_overrides_service_default(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        """
        from app.services import Service
        def run(service: Service):
            consume((lambda saved=service: saved)('data'))
            consume((lambda *, saved=service: saved)(saved='data'))
    """,
    )
    result = repo.run(GUARD)
    assert result.code == 0, result.output
