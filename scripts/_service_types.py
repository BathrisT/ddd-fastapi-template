"""Canonical type inventory; source files are parsed, never imported."""

import ast
from pathlib import Path

from _exception_types import ExceptionTypes, Scope

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
DATA_BASES = {
    "builtins.str",
    "builtins.int",
    "builtins.bool",
    "builtins.float",
    "builtins.complex",
    "builtins.bytes",
    "builtins.bytearray",
    "builtins.memoryview",
    "pydantic.BaseModel",
    "pydantic.main.BaseModel",
    "pydantic_settings.BaseSettings",
    "pydantic_settings.main.BaseSettings",
    "sqlalchemy.orm.DeclarativeBase",
    "sqlalchemy.orm.decl_api.DeclarativeBase",
    "enum.Enum",
    "enum.IntEnum",
    "enum.StrEnum",
    "enum.Flag",
    "enum.IntFlag",
    "typing.NamedTuple",
    "typing.TypedDict",
    "typing_extensions.TypedDict",
    "typing_extensions.NamedTuple",
}
WRAPPERS = {
    "Annotated",
    "FromDishka",
    "Optional",
    "Iterator",
    "AsyncIterator",
    "Generator",
    "AsyncGenerator",
}


class ServiceTypes:
    def __init__(
        self, root: Path, paths: list[Path], composition: list[Path], source: Path | None = None
    ) -> None:
        self.index = ExceptionTypes(root, paths)
        self.root = root
        self.composition = composition
        self.source = source or root / "app"
        self.services: set[str] = set()
        self.functions: dict[str, tuple[Path, ast.FunctionDef | ast.AsyncFunctionDef]] = {}
        self.fields: dict[str, dict[str, set[str]]] = {}
        for path, tree in self.index.trees.items():
            for node in ast.walk(tree):
                if isinstance(node, FUNCTIONS):
                    scope = self.index.scopes[node]
                    self.functions[f"{scope.prefix}.{node.name}"] = (path, node)
        self._inventory()

    def inside(self, path: Path) -> bool:
        return any(path.is_relative_to(directory) for directory in self.composition)

    def resolve(self, node: ast.expr, scope: Scope) -> str:
        if isinstance(node, ast.Subscript):
            return self.resolve(node.value, scope)
        return self.index.resolve(node, scope)

    def bindings(
        self, node: ast.expr, scope: Scope, seen: frozenset = frozenset()
    ) -> list[tuple[ast.expr, Scope]]:
        """Follow ordinary assignment/import aliases without executing imports."""
        if isinstance(node, ast.Attribute):
            prefix = self.resolve(node.value, scope)
            if prefix in self.index.modules:
                return self.bindings(ast.Name(id=node.attr), self.index.modules[prefix], seen)
        if not isinstance(node, ast.Name):
            return [(node, scope)]
        owner = scope
        while node.id not in owner.names and owner.parent:
            owner = owner.parent
        key = (id(owner), node.id)
        if key in seen:
            return []
        result: list[tuple[ast.expr, Scope]] = []
        for binding in owner.names.get(node.id, []):
            if isinstance(binding, ast.expr):
                result.extend(self.bindings(binding, owner, seen | {key}))
            elif isinstance(binding, str):
                module, _, symbol = binding.rpartition(".")
                if module in self.index.modules and symbol in self.index.modules[module].names:
                    result.extend(
                        self.bindings(ast.Name(id=symbol), self.index.modules[module], seen | {key})
                    )
        return result

    def annotation(
        self, node: ast.expr | None, scope: Scope, seen: frozenset = frozenset()
    ) -> set[str]:
        if node is None or id(node) in seen:
            return set()
        seen = seen | {id(node)}
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            try:
                return self.annotation(ast.parse(node.value, mode="eval").body, scope, seen)
            except SyntaxError:
                return set()
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            return self.annotation(node.left, scope, seen) | self.annotation(
                node.right, scope, seen
            )
        if isinstance(node, ast.Subscript):
            base = self.resolve(node.value, scope)
            tail = base.rsplit(".", 1)[-1]
            args = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            if tail in {"type", "Type", "ClassVar", "Literal"}:
                return set()
            if tail in WRAPPERS:
                return self.annotation(args[0], scope, seen)
            if tail in {"Union", "list", "tuple", "dict", "set", "List", "Tuple", "Dict", "Set"}:
                return set().union(*(self.annotation(arg, scope, seen) for arg in args))
            return {base} if base else set()
        name = self.resolve(node, scope)
        if name:
            return {name}
        if isinstance(node, ast.Name):
            owner = scope
            while node.id not in owner.names and owner.parent:
                owner = owner.parent
            return set().union(
                *(
                    self.annotation(value, owner, seen)
                    for value in owner.names.get(node.id, [])
                    if isinstance(value, ast.expr)
                )
            )
        return set()

    def data(self, name: str, seen: frozenset = frozenset()) -> bool:
        if name in DATA_BASES:
            return True
        if name in seen or name not in self.index.classes:
            return False
        path, node = self.index.classes[name]
        scope = self.index.scopes[node]
        if (
            node.name == "BaseDomainException"
            and self.index.is_exception(name)
            and path.is_relative_to(self.source / "domain" / "exceptions")
        ):
            return True
        for decorator in node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if self.resolve(target, scope) == "dataclasses.dataclass":
                return True
        for base in node.bases:
            if self.data(self.resolve(base, scope), seen | {name}):
                return True
            if self._legacy_base(base, scope):
                return True
        return False

    def _legacy_base(self, node: ast.expr, scope: Scope) -> bool:
        if isinstance(node, ast.Call):
            return self.resolve(node.func, scope) in {
                "sqlalchemy.orm.declarative_base",
                "sqlalchemy.ext.declarative.declarative_base",
            }
        return any(
            isinstance(value, ast.Call) and self._legacy_base(value, owner)
            for value, owner in self.bindings(node, scope)
        )

    def method(self, name: str, attribute: str, seen: frozenset = frozenset()) -> str:
        if name in seen:
            return ""
        target = f"{name.split('@')[0]}.{attribute}"
        if target in self.functions:
            return target
        for base in self.index.bases(name):
            if result := self.method(base, attribute, seen | {name}):
                return result
        return ""

    def registration(self, node: ast.expr, scope: Scope) -> bool:
        name = self.resolve(node, scope)
        forms = {"provide", "provide_all", "alias", "from_context"}
        if name in {f"dishka.{form}" for form in forms}:
            return True
        if isinstance(node, ast.Attribute) and node.attr in forms:
            for value, owner in self.bindings(node.value, scope):
                if isinstance(value, ast.Call) and self.index.inherits(
                    self.resolve(value.func, owner), "dishka.Provider"
                ):
                    return True
            if isinstance(node.value, ast.Name) and node.value.id in {"self", "cls"}:
                return any(
                    scope.prefix.startswith(identity.split("@")[0] + ".")
                    and self.index.inherits(identity, "dishka.Provider")
                    for identity in self.index.classes
                )
        return False

    def _inventory(self) -> None:
        for path, tree in self.index.trees.items():
            if not self.inside(path):
                continue
            for node in ast.walk(tree):
                scope = self.index.scopes.get(node)
                if scope is None:
                    continue
                if isinstance(node, ast.Call):
                    target = self.resolve(node.func, scope)
                    if target in self.index.classes:
                        self.services.add(target)
                    if self.registration(node.func, scope):
                        values = [
                            *node.args,
                            *(kw.value for kw in node.keywords if kw.arg in {"source", "provides"}),
                        ]
                        for value in values:
                            self.services.update(self.annotation(value, scope))
                            name = self.resolve(value, scope)
                            if name in self.functions:
                                _, fn = self.functions[name]
                                self.services.update(
                                    self.annotation(fn.returns, self.index.scopes[fn])
                                )
                if isinstance(node, FUNCTIONS):
                    if any(
                        self.registration(d.func if isinstance(d, ast.Call) else d, scope)
                        for d in node.decorator_list
                    ):
                        self.services.update(self.annotation(node.returns, scope))
        self.services = {name for name in self.services if not self.data(name)}

    def field_types(self, name: str, attribute: str, seen: frozenset = frozenset()) -> set[str]:
        if name in seen or name not in self.index.classes:
            return set()
        _, node = self.index.classes[name]
        result: set[str] = set()
        for statement in node.body:
            if (
                isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
                and statement.target.id == attribute
            ):
                result.update(self.annotation(statement.annotation, self.index.scopes[statement]))
        for base in self.index.bases(name):
            result.update(self.field_types(base, attribute, seen | {name}))
        return result
