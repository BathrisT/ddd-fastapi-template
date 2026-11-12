"""Check creation and forwarding of composed service instances without imports."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _project import ROOT, source_root, tool_config  # noqa: E402
from _service_flow import Flow  # noqa: E402
from _service_state import AnalysisLimit  # noqa: E402
from _service_types import ServiceTypes  # noqa: E402


def composition_roots(source: Path) -> list[Path]:
    configured = tool_config("composition").get("composition_roots", [str(source / "composition")])
    if (
        not isinstance(configured, list)
        or not configured
        or not all(isinstance(item, str) and item for item in configured)
    ):
        raise ValueError(
            "[tool.composition].composition_roots должен содержать непустой список путей"
        )
    roots = [(ROOT / item).resolve() for item in configured]
    for root in roots:
        if not root.is_dir() or not root.is_relative_to(source.resolve()):
            raise ValueError(f"[tool.composition].composition_roots: неверный каталог {root}")
        if not any(root.rglob("*.py")):
            raise ValueError(
                f"[tool.composition].composition_roots: в каталоге нет Python-файлов {root}"
            )
    return roots


def main() -> int:
    try:
        source = source_root()
        model = ServiceTypes(ROOT, sorted(source.rglob("*.py")), composition_roots(source), source)
        if model.index.errors:
            raise ValueError("\n".join(model.index.errors))
    except (ValueError, OSError) as error:
        print(f"Ошибка настройки или разбора исходников: {error}")
        return 2
    analysis = Flow(model)
    try:
        findings = analysis.run()
    except (AnalysisLimit, RecursionError) as error:
        print(f"{analysis.location}: SC003 анализ не завершён: {error}")
        return 2
    for path, line, rule, name in findings:
        action = (
            "создан сервис приложения вне композиции"
            if rule == "SC001"
            else "сервис композиции передан аргументом"
        )
        print(f"{path}:{line}: {rule} {action}: {name}")
    if findings:
        return 1
    print(
        f"Создание и передача сервисов: OK; файлов: {len(model.index.trees)}, типов композиции: {len(model.services)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
