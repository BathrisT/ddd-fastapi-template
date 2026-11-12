"""Общее знание ревью-гейта: база диффа, его хэш и артефакты пяти линз.

Модуль заведён потому, что расхождение здесь не даёт ошибки. Оно даёт линзы,
которые смотрели один снимок дерева, и гейт, который сверяет другой, — а это
ровно та беда, от которой гейт и существует. Раньше хэш считался в двух местах
(в `review_gate.py` и командой из `review_prompt.md`), и совпадали они только
потому, что кто-то держал их одинаковыми руками.

Лежит в `.claude/hooks/`, а не в `scripts/`, чтобы гейт остался самодостаточным:
`.claude/` копируется в другой проект целиком и не должен зависеть от того, как
там устроена сборка.

CLI для тех, кому модуль не импортировать (линза считает свой хэш сама):

    python .claude/hooks/_review.py hash
    python .claude/hooks/_review.py base
"""

import hashlib
import math
import re
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path

LENS_COUNT = 5
REVIEW_PROTOCOL = "five-lenses-v1"

# Больше этого числа раундов цикл не имеет смысла: окно сходимости у такого
# ревью 3–5 раундов, а дальше растёт не полнота, а притупление внимания.
# Проверкой не является — гейт раунды не считает; это правило для того, кто
# гоняет цикл.
MAX_ROUNDS = 5

_ARTIFACT = ".review-lens-{lens}.md"
_NOTES = ".review-lens-{lens}.notes.md"
_PACK = ".review-pack.md"
_NUMBER = re.compile(rb"([ \t]*)([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)([ \t]*)")
_INDEX_LINE = re.compile(rb"^index ([0-9a-f]+)\.\.[0-9a-f]+((?: [0-7]{6})?)\n", re.MULTILINE)


class Review:
    """Статические справки о текущем снимке дерева."""

    @staticmethod
    def run_git(cwd: str, *args: str) -> bytes:
        """Сырые байты вывода git.

        Байты, а не текст: хэш считается по ним, а декодирование с заменой
        сминает разные некорректные последовательности в один и тот же символ —
        и два разных диффа получили бы один хэш.

        `core.quotepath=false` — не косметика. По умолчанию git экранирует
        не-ASCII в путях восьмеричными последовательностями
        (`"docs/\\320\\277..."`), и такой путь не совпадает с настоящим именем
        файла: `git diff -- <экранированный путь>` не находит ничего, то есть
        сборщик пакета молча отдал бы пустой раздел. В этом репозитории есть
        `docs/rules/`, так что срабатывает это на первой же правке
        документации, а не в теории.
        """
        result = subprocess.run(
            ["git", "-C", cwd, "-c", "core.quotepath=false", *args],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            check=True,
        )
        return result.stdout

    @staticmethod
    def base(cwd: str) -> str:
        """Дерево, с которым сравниваем: текущий коммит, а до первого — пустое.

        `git diff HEAD` до первого коммита падает с кодом 128 вместо того,
        чтобы показать «всё новое». Это не угол: через это проходит первый
        коммит шаблона и каждого проекта, заведённого из него.

        Хэш пустого дерева спрашивается у git, а не вписан константой: у
        репозитория с `--object-format=sha256` он другой.

        Возвращается РАЗРЕШЁННЫЙ идентификатор коммита, а не строка «HEAD», и
        это не косметика. `HEAD` — символическая ссылка: до коммита и после
        коммита она читается одинаково. Журнал линзы хранит базу, чтобы понять,
        что прошлое ревью закончилось коммитом и заметки пора обнулить, — со
        строкой «HEAD» это сравнение не сработало бы НИКОГДА, и журналы копили
        бы заметки про давно уехавший код. На дифф замена не влияет: `git diff
        <sha>` и `git diff HEAD` дают побайтово одно и то же, потому что в
        заголовках диффа стоят хэши блобов, а не имя ссылки.
        """
        probe = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "-q", "--verify", "HEAD"],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            encoding="utf-8",
        )
        if probe.returncode == 0:
            return probe.stdout.strip()
        return Review.run_git(cwd, "hash-object", "-t", "tree", "--stdin").decode().strip()

    @staticmethod
    def hash(cwd: str, base: str | None = None) -> str:
        """Отпечаток текущего диффа. К нему привязываются вердикты линз.

        CRLF нормализуется в LF: `git add` умеет переписать переносы строк по
        `core.autocrlf`, не изменив ни одного смысла, и без нормализации это
        обнуляло бы уже выданные вердикты.
        """
        base = base or Review.base(cwd)
        paths = [".", ":(exclude,icase)*.md"]
        if Review.coverage_increased(cwd, base):
            paths.append(":(exclude,literal).coverage-baseline")
        raw = Review.run_git(
            cwd, "diff", "--no-renames", "--no-ext-diff", "--no-textconv",
            "--no-color", "--binary", "--full-index", "--ignore-cr-at-eol", base, "--", *paths,
        ).replace(b"\r\n", b"\n")
        # Новый blob ID меняется при LF↔CRLF; старый привязывает ревью ко
        # всему базовому файлу, включая строки вне контекста patch.
        normalized = _INDEX_LINE.sub(rb"index \1..<worktree>\2\n", raw)
        return hashlib.sha256(REVIEW_PROTOCOL.encode() + b"\n" + normalized).hexdigest()[:16]

    @staticmethod
    def coverage_value(raw: bytes) -> tuple[float, bytes] | None:
        """Число и остальные байты файла; формат и комментарии сохраняются."""
        lines = raw.replace(b"\r\n", b"\n").split(b"\n")
        active = [i for i, line in enumerate(lines) if line.strip() and not line.lstrip().startswith(b"#")]
        if len(active) != 1:
            return None
        index = active[0]
        match = _NUMBER.fullmatch(lines[index])
        if match is None:
            return None
        value = float(match[2])
        if not math.isfinite(value) or not 0 <= value <= 100:
            return None
        lines[index] = match[1] + b"<coverage>" + match[3]
        return value, b"\n".join(lines)

    @staticmethod
    def coverage_increased(cwd: str, base: str) -> bool:
        """Исключается только численное повышение обычного файла к базе."""
        name = ".coverage-baseline"
        entry = Review.run_git(cwd, "ls-tree", base, "--", name).split()
        if len(entry) < 3 or entry[0] not in (b"100644", b"100755"):
            return False
        path = Path(cwd) / name
        try:
            if not stat.S_ISREG(path.lstat().st_mode):
                return False
            current = path.read_bytes()
        except FileNotFoundError:
            return False
        # Git учитывает mode индекса и на системах с core.filemode=false.
        delta = Review.run_git(cwd, "diff", "--raw", "--no-renames", base, "--", name)
        if delta and delta.split()[1] != entry[0]:
            return False
        previous = Review.coverage_value(Review.run_git(cwd, "show", f"{base}:{name}"))
        updated = Review.coverage_value(current)
        return bool(previous and updated and updated[0] > previous[0] and updated[1] == previous[1])

    @staticmethod
    def changed_files(cwd: str, base: str) -> list[tuple[int, int, str]]:
        """`(добавлено, удалено, путь)`. У бинарных файлов счётчики нулевые.

        **`--no-renames` обязателен, и это не косметика.** С определением
        переименований (оно включено по умолчанию) git схлопывает пару в одну
        строку с фигурными скобками:

            10  2   app/application/ports/{a.py => repositories/b.py}

        Такой путь начинается с `app/`, но не кончается на `.py` — двенадцать
        строк не попадают в счёт порога, и правка из одних переименований с
        правками считается НУЛЁМ: гейт пропускает её без ревью, молча. Тот же
        путь уезжает в `build_pack.py` как pathspec, `git diff` по нему не
        находит ничего, и файл отрисовывается в пакете пустым — линза ставит
        CLEAN файлу, которого ей не показали. Проверено на коммите `9f6aa47`
        этого репозитория: 71 строка в `app/` вместо 50 и три пустых раздела
        в пакете.

        Без определения переименований пара разваливается на удаление и
        добавление с настоящими путями: обе половины считаются и обе видны.
        """
        out = Review.run_git(cwd, "diff", base, "--numstat", "--no-renames").decode(
            "utf-8", errors="replace"
        )
        files: list[tuple[int, int, str]] = []
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            added, deleted, path = parts[0], parts[1], parts[2]
            files.append(
                (
                    int(added) if added.isdigit() else 0,
                    int(deleted) if deleted.isdigit() else 0,
                    path,
                )
            )
        return files

    @staticmethod
    def output_dir(cwd: str) -> Path:
        """Временные материалы ревью по текущей локальной дате."""
        path = Path(cwd) / ".scratchpad" / datetime.now().astimezone().strftime("%Y-%m-%d") / "review"
        path.mkdir(parents=True, exist_ok=True)
        return path

    @staticmethod
    def artifact(output_dir: Path, lens: int) -> Path:
        return output_dir / _ARTIFACT.format(lens=lens)

    @staticmethod
    def notes(output_dir: Path, lens: int) -> Path:
        """Один межраундовый журнал на каждую из пяти разных линз."""
        directory = output_dir.parents[2] / ".claude"
        directory.mkdir(parents=True, exist_ok=True)
        return directory / _NOTES.format(lens=lens)

    @staticmethod
    def pack(output_dir: Path) -> Path:
        return output_dir / _PACK


if __name__ == "__main__":
    _cwd = sys.argv[2] if len(sys.argv) > 2 else "."
    _what = sys.argv[1] if len(sys.argv) > 1 else "hash"
    if _what == "base":
        print(Review.base(_cwd))
    elif _what == "hash":
        print(Review.hash(_cwd))
    else:
        print(f"неизвестная команда: {_what}; ожидается hash или base", file=sys.stderr)
        sys.exit(2)
