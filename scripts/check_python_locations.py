"""Каталоги Python-кода перечислены явно; папки с точкой исключены автоматически."""

import os
import sys
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _project import ROOT, tool_config  # noqa: E402


def check() -> list[str]:
    setting = "[tool.python_locations].allowed_directories"
    configured = tool_config("python_locations").get("allowed_directories")
    if not isinstance(configured, list) or not configured:
        return [f"{setting}: требуется непустой список разрешённых каталогов"]
    allowed: list[PurePosixPath] = []
    for value in configured:
        if (
            not isinstance(value, str)
            or not value
            or value in {".", ".."}
            or any(char in value for char in "\\:*?[]")
            or value.startswith("/")
            or any(part in {"", ".", ".."} for part in value.split("/"))
        ):
            return [f"{setting}: {value!r} — нужен относительный каталог без шаблонов и переходов"]
        directory = ROOT / value
        if not directory.is_dir():
            return [f"{setting}: каталог {value!r} не существует"]
        allowed.append(PurePosixPath(value))
    errors: list[str] = []

    def on_error(error: OSError) -> None:
        raise error

    for current, directories, filenames in os.walk(ROOT, onerror=on_error):
        directories[:] = [name for name in directories if not name.startswith(".")]
        for filename in filenames:
            path = PurePosixPath((Path(current) / filename).relative_to(ROOT).as_posix())
            if path.suffix == ".py" and not any(directory in path.parents for directory in allowed):
                errors.append(
                    f"{path}: Python-файл вне разрешённых каталогов; добавь каталог в {setting}"
                )
    return errors


def main() -> int:
    try:
        errors = check()
    except OSError as error:
        print(f"ОШИБКА ЧТЕНИЯ: {error}")
        return 2
    if errors:
        print("\n".join(errors))
        return 1
    print("Python locations: расположение .py проверено. OK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
