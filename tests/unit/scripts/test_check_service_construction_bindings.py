"""Захваты match и аргументы по умолчанию сохраняют происхождение сервиса."""

import pytest

from tests.unit.scripts.conftest import Repo
from tests.unit.scripts.test_check_service_construction import GUARD, prepare


@pytest.mark.parametrize(
    "body",
    [
        "match service:\n    case alias:\n        consume(alias)",
        "match service:\n    case Service() as alias:\n        consume(alias)",
        "match [service, 'data']:\n    case [alias, _]:\n        consume(alias)",
        "match ['data', service]:\n    case [_, *tail]:\n        consume(tail)",
        "match {'repo': service}:\n    case {'repo': alias}:\n        consume(alias)",
        "match {'data': 'ok', 'repo': service}:\n    case {'data': _, **rest}:\n        consume(rest)",
        "match service:\n    case alias if consume(alias):\n        pass",
        "match [service]:\n    case [alias] | (alias,):\n        consume(alias)",
        "match service:\n    case alias if flag:\n        pass\nconsume(alias)",
        "match {'data': 'ok', 'repo': service}:\n    case {'unknown': alias}:\n        consume(alias)",
        "box = {}\nmatch box:\n    case alias:\n        alias['repo'] = service\nconsume(box)",
    ],
)
def test_match_binding_retains_service(repo: Repo, body: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        + "\n".join("    " + line for line in body.splitlines()),
    )

    result = repo.run(GUARD)

    assert result.code == 1, result.output
    assert "SC002" in result.output


@pytest.mark.parametrize(
    "body",
    [
        "match [service, 'data']:\n    case [_, data]:\n        consume(data)",
        "match {'repo': service, 'data': 'ok'}:\n    case {'data': data}:\n        consume(data)",
        "match {'repo': service, 'data': 'ok'}:\n    case {'repo': _, **data}:\n        consume(data)",
        "match [service, 'data']:\n    case [_, *data]:\n        consume(data)",
        "match [service, 'data', 'end']:\n    case [_, *data, 'end']:\n        consume(data)",
    ],
)
def test_match_data_sibling_is_allowed(repo: Repo, body: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\ndef run(service: Service):\n"
        + "\n".join("    " + line for line in body.splitlines()),
    )

    result = repo.run(GUARD)

    assert result.code == 0, result.output


@pytest.mark.parametrize("suffix", [False, True])
@pytest.mark.parametrize(("index", "expected_code"), [(0, 0), (1, 1)])
def test_star_capture_reindexes_items(
    repo: Repo, suffix: bool, index: int, expected_code: int
) -> None:
    prepare(repo)
    items = "['prefix', 'data', service, 'end']" if suffix else "['prefix', 'data', service]"
    pattern = "[_, *tail, 'end']" if suffix else "[_, *tail]"
    repo.write(
        "app/use.py",
        "from app.services import Service\n"
        "def run(service: Service):\n"
        f"    match {items}:\n"
        f"        case {pattern}:\n"
        f"            consume(tail[{index}])\n",
    )

    result = repo.run(GUARD)

    assert result.code == expected_code, result.output
    if expected_code:
        assert "SC002" in result.output


@pytest.mark.parametrize("pattern", ["Holder(repo=alias)", "Holder(alias)"])
def test_class_pattern_retains_service_field(repo: Repo, pattern: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\n"
        "class Holder:\n"
        "    __match_args__ = ('repo',)\n"
        "def run(service: Service):\n"
        "    holder = Holder()\n"
        "    holder.repo = service\n"
        "    match holder:\n"
        f"        case {pattern}:\n"
        "            consume(alias)\n",
    )

    result = repo.run(GUARD)

    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_positional_data_class_pattern_retains_typed_service_field(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from dataclasses import dataclass\n"
        "from app.services import Service\n"
        "@dataclass\n"
        "class Holder:\n"
        "    repo: Service\n"
        "def run(holder: Holder):\n"
        "    match holder:\n"
        "        case Holder(alias):\n"
        "            consume(alias)\n",
    )

    result = repo.run(GUARD)

    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_class_pattern_uses_declared_field_type_for_unknown_subject(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\n"
        "class Holder:\n"
        "    repo: Service\n"
        "def run(holder: object):\n"
        "    match holder:\n"
        "        case Holder(repo=alias):\n"
        "            consume(alias)\n",
    )

    result = repo.run(GUARD)

    assert result.code == 1, result.output
    assert "SC002" in result.output


@pytest.mark.parametrize("prefix", ["def", "async def"])
@pytest.mark.parametrize("parameter", ["saved: object = service", "*, saved: object = service"])
def test_function_default_retains_service(repo: Repo, prefix: str, parameter: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\n"
        "async def run(service: Service):\n"
        f"    {prefix} forward({parameter}) -> object:  # allow-nested-def: фиксирует зависимость\n"
        "        return saved\n"
        f"    consume({'await ' if prefix == 'async def' else ''}forward())\n",
    )

    result = repo.run(GUARD)

    assert result.code == 1, result.output
    assert "SC002" in result.output


@pytest.mark.parametrize(
    ("parameter", "argument"),
    [("saved: object = service", "'data'"), ("*, saved: object = service", "saved='data'")],
)
def test_explicit_data_replaces_function_default(repo: Repo, parameter: str, argument: str) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\n"
        "def run(service: Service):\n"
        f"    def forward({parameter}) -> None:  # allow-nested-def: фиксирует зависимость\n"
        "        consume(saved)\n"
        f"    forward({argument})\n",
    )

    result = repo.run(GUARD)

    assert result.code == 0, result.output


def test_default_is_bound_at_definition_before_reassignment(repo: Repo) -> None:
    prepare(repo)
    repo.write(
        "app/use.py",
        "from app.services import Service\n"
        "def run(service: Service):\n"
        "    def forward(saved: object = service) -> object:  # allow-nested-def: фиксирует зависимость\n"
        "        return saved\n"
        "    service = 'data'\n"
        "    consume(forward())\n",
    )

    result = repo.run(GUARD)

    assert result.code == 1, result.output
    assert "SC002" in result.output


def test_module_function_default_from_composition(repo: Repo) -> None:
    prepare(repo, "ready = Service()")
    repo.write(
        "app/use.py",
        "from app.composition.root import ready\n"
        "def forward(saved: object = ready) -> object:\n"
        "    return saved\n"
        "consume(forward())\n",
    )

    result = repo.run(GUARD)

    assert result.code == 1, result.output
    assert "SC002" in result.output
