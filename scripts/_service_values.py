"""Small abstract values preserve service origin and container members."""

from dataclasses import dataclass, field


@dataclass
class Value:
    types: frozenset[str] = frozenset()
    services: frozenset[str] = frozenset()
    symbols: frozenset[str] = frozenset()
    items: dict[object, "Value"] = field(default_factory=dict)
    known: bool = False

    def carried(self, seen: frozenset[int] = frozenset()) -> frozenset[str]:
        if id(self) in seen:
            return frozenset()
        return self.services | frozenset().union(
            *(item.carried(seen | {id(self)}) for item in self.items.values())
        )


def merge(*values: Value, memo: dict[tuple[int, ...], Value] | None = None) -> Value:
    if not values:
        return Value()
    if len(values) == 1:
        return values[0]
    memo = {} if memo is None else memo
    identity = tuple(id(value) for value in values)
    if identity in memo:
        return memo[identity]
    keys = set().union(*(value.items.keys() for value in values))
    result = Value(
        types=frozenset().union(*(value.types for value in values)),
        services=frozenset().union(*(value.services for value in values)),
        symbols=frozenset().union(*(value.symbols for value in values)),
        known=all(value.known for value in values),
    )
    memo[identity] = result
    result.items = {
        key: merge(*(v.items[key] for v in values if key in v.items), memo=memo) for key in keys
    }
    return result
