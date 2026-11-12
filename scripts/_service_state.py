"""Stable state signatures and explicit limits for expanding abstract graphs."""

from _service_values import Value


class AnalysisLimit(Exception):
    """The analysis must stop visibly instead of accepting incomplete work."""


def signature(groups: dict[str, dict[str, Value]]) -> tuple:
    seen: dict[int, int] = {}
    nodes: list[tuple] = []

    def visit(value: Value, depth: int) -> int:
        if id(value) in seen:
            return seen[id(value)]
        if depth > 64 or len(nodes) >= 10000:
            raise AnalysisLimit("абстрактный граф превысил глубину 64 или 10000 узлов")
        index = len(nodes)
        seen[id(value)] = index
        nodes.append(())
        items = tuple(
            (repr(key), visit(child, depth + 1))
            for key, child in sorted(value.items.items(), key=lambda item: repr(item[0]))
        )
        nodes[index] = (value.types, value.services, value.symbols, value.known, items)
        return index

    roots = tuple(
        (group, key, visit(value, 0))
        for group, env in sorted(groups.items())
        for key, value in sorted(env.items())
    )
    return roots, tuple(nodes)


def join_environments(*environments: dict[str, Value]) -> dict[str, Value]:
    from _service_values import merge

    memo: dict[tuple[int, ...], Value] = {}
    return {
        key: merge(*(env.get(key, Value()) for env in environments), memo=memo)
        for key in set().union(*(env.keys() for env in environments))
    }
