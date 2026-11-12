"""Статическое разрешение имён исключений: импорты, области видимости и наследование.

Исходники приложения не импортируются. Неизвестное выражение остаётся
неизвестным: имя с суффиксом Error само по себе не доказывает наследование.
"""

import ast
import builtins
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Scope:
    module: str
    prefix: str
    parent: "Scope | None" = None
    names: dict[str, list[str | ast.expr | None]] = field(default_factory=dict)
    is_class: bool = False

    def bind(self, name: str, value: str | ast.expr | None) -> None:
        self.names.setdefault(name, []).append(value)


class ExceptionTypes:
    def __init__(self, root: Path, paths: list[Path]) -> None:
        self.modules: dict[str, Scope] = {}
        self.scopes: dict[ast.AST, Scope] = {}
        self.classes: dict[str, tuple[Path, ast.ClassDef]] = {}
        self.trees: dict[Path, ast.Module] = {}
        self.errors: list[str] = []
        self.root = root
        for path in paths:
            relative = path.relative_to(root)
            parts = list(relative.with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            module = ".".join(parts)
            scope = Scope(module, module)
            self.modules[module] = scope
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(relative))
            except (SyntaxError, UnicodeError) as error:
                self.errors.append(f"{relative.as_posix()}: {error}")
                continue
            self.trees[path] = tree
            package = module if path.name == "__init__.py" else module.rpartition(".")[0]
            self._bind(tree, scope, path, package)

    def _bind(self, node: ast.AST, scope: Scope, path: Path, package: str) -> None:
        self.scopes[node] = scope
        if isinstance(node, ast.Import):
            for alias in node.names:
                scope.bind(
                    alias.asname or alias.name.split(".")[0],
                    alias.name if alias.asname else alias.name.split(".")[0],
                )
        elif isinstance(node, ast.ImportFrom):
            parts = package.split(".")
            prefix = parts[: len(parts) - node.level + 1] if node.level else []
            module = ".".join([*prefix, *([node.module] if node.module else [])])
            for alias in node.names:
                scope.bind(alias.asname or alias.name, f"{module}.{alias.name}")
        elif isinstance(node, ast.Assign | ast.AnnAssign | ast.NamedExpr):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                for item in ast.walk(target):
                    if isinstance(item, ast.Name):
                        scope.bind(item.id, node.value)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            scope.bind(node.name, None)
        elif isinstance(node, ast.For | ast.AsyncFor):
            for item in ast.walk(node.target):
                if isinstance(item, ast.Name):
                    scope.bind(item.id, None)
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            for item in ast.walk(node.optional_vars):
                if isinstance(item, ast.Name):
                    scope.bind(item.id, None)
        elif isinstance(node, ast.MatchAs | ast.MatchStar) and node.name:
            scope.bind(node.name, None)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            scope.bind(node.rest, None)
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            name = getattr(node, "name", "<lambda>")
            qualified = f"{scope.prefix}.{name}"
            if isinstance(node, ast.ClassDef):
                identity = f"{qualified}@{node.lineno}"
                scope.bind(name, identity)
                self.classes[identity] = (path, node)
                for base in node.bases:
                    self._bind(base, scope, path, package)
            else:
                scope.bind(name, qualified)
            # Методы не замыкаются на имена класса: Python ищет их в модуле.
            parent = scope
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and scope.is_class:
                parent = scope.parent or scope
            child = Scope(scope.module, qualified, parent, is_class=isinstance(node, ast.ClassDef))
            if not isinstance(node, ast.ClassDef):
                args = node.args
                for arg in [
                    *args.posonlyargs,
                    *args.args,
                    *args.kwonlyargs,
                    args.vararg,
                    args.kwarg,
                ]:
                    if arg is not None:
                        child.bind(arg.arg, None)
            body = node.body if not isinstance(node, ast.Lambda) else [node.body]
            for item in body:
                self._bind(item, child, path, package)
            return
        for child in ast.iter_child_nodes(node):
            self._bind(child, scope, path, package)

    def resolve(self, node: ast.expr, scope: Scope, seen: frozenset = frozenset()) -> str:
        if isinstance(node, ast.Name):
            if node.id in {"Exception", "BaseException", "RuntimeError"}:
                return f"builtins.{node.id}"
            owner = scope
            while node.id not in owner.names and owner.parent is not None:
                owner = owner.parent
            if node.id not in owner.names:
                return f"builtins.{node.id}" if hasattr(builtins, node.id) else ""
            key = (id(owner), node.id)
            if key in seen:
                return ""
            candidates = {
                self.resolve(value, owner, seen | {key})
                if isinstance(value, ast.expr)
                else self._export(value, seen | {key})
                if isinstance(value, str)
                else ""
                for value in owner.names[node.id]
            }
            # Позднее присваивание не доказывает тип на всех путях исполнения.
            generic = candidates & {
                "builtins.Exception",
                "builtins.BaseException",
                "builtins.RuntimeError",
            }
            if generic:
                return sorted(generic)[0]
            return next(iter(candidates)) if len(candidates) == 1 else ""
        if isinstance(node, ast.Attribute):
            prefix = self.resolve(node.value, scope, seen)
            return self._export(f"{prefix}.{node.attr}", seen) if prefix else ""
        if isinstance(node, ast.Call):
            target = self.resolve(node.func, scope, seen)
            if (
                target in self.classes
                or target.startswith("builtins.")
                and self.is_exception(target)
            ):
                return target
        return ""

    def _export(self, name: str, seen: frozenset) -> str:
        module, _, symbol = name.rpartition(".")
        scope = self.modules.get(module)
        if (
            name in self.classes
            or scope is None
            or symbol not in scope.names
            or scope.names[symbol] == [name]
        ):
            return name
        return self.resolve(ast.Name(id=symbol), scope, seen)

    def bases(self, name: str) -> set[str]:
        if name not in self.classes:
            return set()
        _, node = self.classes[name]
        return {self.resolve(base, self.scopes[node]) for base in node.bases}

    def inherits(self, name: str, base: str, seen: frozenset = frozenset()) -> bool:
        if name == base:
            return True
        if name in seen:
            return False
        return any(self.inherits(parent, base, seen | {name}) for parent in self.bases(name))

    def is_exception(self, name: str, seen: frozenset = frozenset()) -> bool:
        if not name or name in seen:
            return False
        if name.startswith("builtins."):
            value = getattr(builtins, name.split(".")[-1], None)
            return isinstance(value, type) and issubclass(value, BaseException)
        if name in self.classes:
            return any(self.is_exception(base, seen | {name}) for base in self.bases(name))
        # Внешнюю библиотеку не исполняем: её Error/Exception считаем ошибкой
        # только для проверки расположения, никогда для разрешения raise.
        return name.endswith(("Error", "Exception"))
