"""Lambda используется сразу; вложенная функция требует объяснённого исключения."""

import ast
import io
import sys
import tokenize
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _project import ROOT, source_root  # noqa: E402

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
MARKER = "# allow-nested-def:"


def check_file(path: Path) -> list[str]:
    relative = path.relative_to(ROOT).as_posix()
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=relative)
        comments = {
            token.start[0]: token.string
            for token in tokenize.generate_tokens(io.StringIO(source).readline)
            if token.type == tokenize.COMMENT
        }
    except (OSError, SyntaxError, UnicodeError, tokenize.TokenError) as error:
        return [f"{relative}: ошибка чтения Python: {error}"]
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    errors: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Lambda):
            parent = parents.get(node)
            inline = isinstance(parent, ast.Call) or (
                isinstance(parent, ast.keyword) and isinstance(parents.get(parent), ast.Call)
            )
            if not inline:
                errors.append(
                    f"{relative}:{node.lineno}: lambda разрешена только непосредственно в вызове; "
                    "сохранение в переменную, поле, контейнер или возврат запрещены"
                )
        if not isinstance(node, FUNCTIONS):
            continue
        ancestor = parents.get(node)
        while ancestor is not None and not isinstance(ancestor, FUNCTIONS):
            ancestor = parents.get(ancestor)
        if ancestor is None:
            continue
        end = max(node.lineno, node.body[0].lineno - 1)
        justified = any(
            comment.startswith(MARKER) and bool(comment[len(MARKER) :].strip())
            for line, comment in comments.items()
            if node.lineno <= line <= end
        )
        if not justified:
            errors.append(
                f"{relative}:{node.lineno}: вложенная функция {node.name} требует "
                f"{MARKER} причина на строках её заголовка"
            )
    return errors


def main() -> int:
    errors = [error for path in sorted(source_root().rglob("*.py")) for error in check_file(path)]
    if errors:
        print("\n".join(errors))
        return 1
    print("Функции: lambda используется сразу, вложенные определения обоснованы. OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
