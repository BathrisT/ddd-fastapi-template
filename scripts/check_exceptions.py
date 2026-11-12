"""В ядре разрешены доменные и конкретные встроенные ошибки; определения — в exceptions/."""

import ast
import builtins
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _exception_types import ExceptionTypes  # noqa: E402
from _project import ROOT, source_root, tool_config  # noqa: E402

PROTECTED = {"domain", "application", "infrastructure"}
GENERIC = {f"builtins.{name}" for name in ("Exception", "BaseException", "RuntimeError")}


def specific_builtin(name: str) -> bool:
    exception = getattr(builtins, name.rpartition(".")[2], None)
    return (
        name.startswith("builtins.")
        and name not in GENERIC
        and isinstance(exception, type)
        and issubclass(exception, Exception)
    )


def check() -> list[str]:
    app = source_root()
    roots = {app, ROOT / "scripts", ROOT / "migrations"}
    for folder in tool_config("python_locations").get("allowed_directories", []):
        if isinstance(folder, str) and (ROOT / folder).resolve().is_relative_to(ROOT):
            roots.add(ROOT / folder)
    paths = {
        path
        for root in roots
        for path in root.rglob("*.py")
        if not path.is_relative_to(ROOT / "tests")
    }
    index = ExceptionTypes(ROOT, sorted(paths))
    errors = list(index.errors)
    base_module = ".".join((*app.relative_to(ROOT).parts, "domain", "exceptions"))
    scope = index.modules.get(base_module)
    base = index.resolve(ast.Name(id="BaseDomainException"), scope) if scope else ""
    definition = index.classes.get(base)
    if (
        definition is None
        or definition[1].name != "BaseDomainException"
        or definition[0].parent != app / "domain" / "exceptions"
        or index.bases(base) != {"builtins.Exception"}
    ):
        errors.append(
            "BaseDomainException должен быть определён в domain/exceptions/ и наследовать Exception"
        )
        base = ""
    for name, (path, node) in index.classes.items():
        if not path.is_relative_to(app) or not index.is_exception(name):
            continue
        relative = path.relative_to(app)
        layer = relative.parts[0]
        location = f"{path.relative_to(ROOT).as_posix()}:{node.lineno}"
        if len(relative.parts) < 3 or relative.parts[1] != "exceptions":
            errors.append(f"{location}: определение {node.name} должно быть в {layer}/exceptions/")
        if layer in PROTECTED and base and not index.inherits(name, base):
            errors.append(
                f"{location}: исключение {node.name} должно наследовать BaseDomainException"
            )
    for path, tree in index.trees.items():
        relative = path.relative_to(ROOT).as_posix()
        protected = path.is_relative_to(app) and path.relative_to(app).parts[0] in PROTECTED
        for node in ast.walk(tree):
            if not isinstance(node, ast.Raise) or node.exc is None:
                continue
            target = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            name = index.resolve(target, index.scopes[node])
            if name in GENERIC:
                errors.append(
                    f"{relative}:{node.lineno}: запрещён явный raise {name}; используй конкретную ошибку"
                )
            elif protected and not (
                specific_builtin(name) or base and name and index.inherits(name, base)
            ):
                errors.append(
                    f"{relative}:{node.lineno}: тип raise должен наследовать BaseDomainException "
                    "либо быть конкретным встроенным наследником Exception"
                )
    return errors


def main() -> int:
    errors = check()
    if errors:
        print("\n".join(errors))
        return 1
    print("Exceptions: типы raise и каталоги определений проверены. OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
