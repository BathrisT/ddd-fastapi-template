#!/usr/bin/env python3
"""PreToolUse gate for `git commit`: require a fresh semantic review of the diff.

Registered on the Bash tool in `.claude/settings.json`, so it fires on every
Bash call — it exits early (silently) for anything that isn't a `git commit`.
Only once a command is confirmed to be a commit does any of the below apply.

Deterministic checks (style/types/layers/tests/security) already run via
`make precommit` — this hook is not a replacement for that. For commits that
touch enough of `app/**/*.py` (see TRIVIAL_LINE_THRESHOLD below — smaller or
non-app diffs skip this entirely), it blocks `git commit` until the review
is complete: five distinct lenses, one pass each, all CLEAN for the same hash.
Every lens leaves `.scratchpad/YYYY-MM-DD/review/.review-lens-<lens>.md`.
All five read one shared `.review-pack.md` and keep separate notes there.
A meaningful edit invalidates all five reviews and requires a complete fresh
round. Markdown edits and a pure valid coverage-baseline increase are exempt
from the hash; code, other configuration, and baseline reductions are not.

There's deliberately no orchestrator-authored summary artifact (no
`.last-review.md`) — a single self-report is one file an agent could write
without ever spawning a subagent. Instead every lens writes its own artifact,
hash-stamped from the hash `_review.py` computes, with its own verdict.

Artifacts are written by `lens_verdict.py`, never with the Write tool. That
keeps one owner for the format and moves the "does this hash match the pack I
reviewed" check from the agent's eyes into code — but it also sidesteps a
practical failure: an agent writing the file a commit gate reads is, from
outside, indistinguishable from an agent manufacturing its own approval, and
the auto-mode classifier blocks it on that reading, non-deterministically. A
`permissions.allow` rule only softened that; `autoMode` classifier rules can't
be set from repo settings at all (only user/flag/managed sources are trusted,
precisely because a repo is controllable by whoever is being classified).

This is NOT cryptographic proof that subagents were actually spawned — a
static file has no way to prove who wrote it, and nothing here stops an agent
from writing all of them by hand. What it does guarantee is that every pass
(real or not) is staked to the exact same diff snapshot, closing the weaker but
real risk of reviews silently covering different tree states. If a finding is
real, either fix it (which changes the hash and forces a fresh round) or, if
the finding is judged wrong, bypass via the kill switch below — there is no
"dispute in the commit message" path baked into the gate itself.

See CLAUDE.md for the short version. Once a command is confirmed to be a
commit, an internal error in the gate logic below denies with diagnostics
rather than either silently allowing (that previously hid a real bug — see
git history) or permanently blocking (the kill switch still bypasses this
branch too).
"""

import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _review import LENS_COUNT, MAX_ROUNDS, REVIEW_PROTOCOL, Review  # noqa: E402

# Counts only added+deleted lines in app/**/*.py — that's the only code whose
# logic bugs this gate exists to catch. Docs, config, tests, tooling
# (.claude/**, scripts/**, Makefile, tests/**, *.md, ...) never count toward
# this threshold, however large the diff — a 500-line docs-only or
# review-gate-only change is still trivial by this gate's definition.
TRIVIAL_LINE_THRESHOLD = 20
KILL_SWITCH_NAME = ".review-gate-disabled"
# A one-off bypass must not become a permanent, invisible one: the file is
# gitignored (`.claude/*`) and unbounded staleness had no reminder anywhere.
# 1h from mtime, not ctime — Windows' st_ctime is creation time, not "last
# touched", which would make an old-but-recently-rewritten switch read as
# fresh on Linux and stale on Windows. Deliberately not refreshed by use: a
# commit going through under an active switch does not extend the window —
# it's a bypass for the situation at hand, not a renewable "gate off" toggle.
KILL_SWITCH_TTL_SECONDS = 60 * 60

# Инструменты, через которые можно выполнить `git commit`. Список обязан
# совпадать с matcher'ом в .claude/settings.json — иначе гейт просто не
# позовут, и это не гипотетика: на Windows агент коммитил через PowerShell,
# пока хук висел только на Bash.
SHELL_TOOLS = frozenset({"Bash", "PowerShell"})

# Matches a `git commit` invocation as its own command/segment (after start of
# string or a chain operator), tolerating a handful of leading global flags
# like `-C <path>`. Deliberately conservative — false negatives just mean the
# gate doesn't fire; false positives just mean an extra unnecessary review.
#
# `git` тут — не обязательно голое слово: на Windows пишут `git.exe`, а
# описание PowerShell-инструмента прямо учит звать нативные exe через
# `& "C:/.../git.exe"`. Разделителем перед командой считается ещё и `(`, `{`,
# `&` — формы `(git commit ...)`, `if (...) { git commit ... }` встречаются в
# том же PowerShell. Ложное срабатывание стоит одного лишнего ревью, ложный
# пропуск — фичи, уехавшей в master без единой линзы; такое в истории этого
# файла уже было, ровно на этой ОС.
#
# Собирается из кусков, потому что то же самое нужно `STAGING_RE`, а
# разошедшиеся регулярки — это дыра, которую не видно ни одной из них.
#
# Запускаторы перечислены поимённо, а не «любое слово перед git»: последнее
# ловило бы и `echo "git commit"` в тексте скрипта, а отказ на безобидной
# команде стоит пяти линз. Список может устареть, но устаревает он в сторону
# уже известную и видимую в ревью.
_LAUNCHER = r"(?:(?:poetry|pdm|uv|pipenv|hatch|rye|npx|pnpm|yarn|bun|sudo|env|nice|time)\s+(?:run\s+|exec\s+)?)*"
# `git`, `git.exe`, `/usr/bin/git`, `"C:/Program Files/Git/bin/git.exe"` —
# путь может быть в кавычках и с пробелами, поэтому внутри кавычек пробел
# разрешён, а снаружи нет.
_GIT = r"(?:\"[^\"]*[/\\]git(?:\.exe)?\"|'[^']*[/\\]git(?:\.exe)?'|(?:\S*[/\\])?git(?:\.exe)?)"
# Начало строки или граница команды. `(`, `{` и `&` — формы PowerShell:
# `(git commit ...)`, `if (...) { git commit ... }`, `& "путь\git.exe" ...`.
_BOUNDARY = r"(?:^|[;&|(){}]|\n)\s*(?:&\s*)?"
_FLAGS = r"(?:-[A-Za-z-]+(?:[= ]\S+)?\s+)*"

COMMIT_RE = re.compile(
    # `commit(?![-\w])`, а не `commit\b`: граница слова стоит и перед дефисом,
    # поэтому `\b` ловил бы `git commit-graph write` — команду, которая ничего
    # не коммитит.
    rf"{_BOUNDARY}{_LAUNCHER}(?:\S+=\S+\s+)*{_GIT}\s+{_FLAGS}commit(?![-\w])"
)

# Staging chained into the same shell call as the commit (`git add -A && git
# commit -m ...`). This hook is PreToolUse: it runs BEFORE the command, so at
# check time those files are still untracked — and `git diff` never reports
# untracked files. A brand-new 300-line module would therefore count as zero
# changed lines, fall under TRIVIAL_LINE_THRESHOLD, and be committed without a
# single lens ever seeing it. Same class of hole as the PowerShell one in the
# note at the bottom of this file, just via the index instead of the shell.
#
# `git commit -a` is NOT this hole and deliberately isn't matched: it stages
# only already-tracked modifications, which `git diff HEAD` shows regardless of
# whether they're staged.
STAGING_RE = re.compile(
    rf"{_BOUNDARY}{_LAUNCHER}(?:\S+=\S+\s+)*{_GIT}\s+{_FLAGS}(?:add|stage)(?![-\w])"
)

# This repo's convention: no AI co-authorship trailers in commit messages.
# Checked unconditionally — unlike the semantic review gate below, this is a
# plain deterministic rule with no false-positive risk, so it isn't subject
# to the kill switch or the trivial/doc-only bypasses.
COAUTHOR_RE = re.compile(r"co-authored-by", re.IGNORECASE)


def allow() -> None:
    sys.exit(0)


def deny(reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
    )
    sys.exit(0)


def is_commit_command(command: str) -> bool:
    return bool(COMMIT_RE.search(command))


def parse_artifact(text: str) -> dict[str, str]:
    record: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            record[key.strip()] = value.strip()
    return record


def reviews_complete(output_dir: Path, diff_hash: str) -> tuple[bool, list[str]]:
    """Все пять разных линз должны оставить CLEAN текущего протокола и хэша."""
    problems: list[str] = []
    for lens in range(1, LENS_COUNT + 1):
        path = Review.artifact(output_dir, lens)
        if not path.exists():
            problems.append(f"{path.name} (нет файла)")
            continue
        record = parse_artifact(path.read_text(encoding="utf-8"))
        if record.get("review_protocol") != REVIEW_PROTOCOL or "copy" in record:
            problems.append(f"{path.name} (устаревший формат ревью)")
        elif record.get("lens") != str(lens):
            problems.append(f"{path.name} (не тот номер линзы внутри файла)")
        elif record.get("reviewed_hash") != diff_hash:
            problems.append(f"{path.name} (хэш от другого снимка дерева)")
        elif record.get("verdict") != "CLEAN":
            problems.append(f"{path.name} (линза не сказала CLEAN)")
    return not problems, problems


def kill_switch_active(claude_dir: Path) -> bool:
    path = claude_dir / KILL_SWITCH_NAME
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return False
    # Fail-closed on a backward clock jump (NTP resync, VM snapshot restore):
    # a negative age must not read as "within TTL" and leave the switch
    # active indefinitely — that breaks the "expires in an hour" promise the
    # deny message makes.
    age = time.time() - mtime
    return 0 <= age <= KILL_SWITCH_TTL_SECONDS


def run_commit_gate(payload: dict, command: str) -> None:
    if COAUTHOR_RE.search(command):
        deny(
            "Коммит заблокирован: сообщение коммита содержит "
            "Co-Authored-By-трейлер.\n\n"
            "В этом репозитории коммиты не должны нести AI co-authorship "
            "атрибуцию — убери трейлер (и любую отсылающую к нему строку) "
            "из сообщения коммита и повтори `git commit` без него."
        )

    cwd = payload.get("cwd") or "."
    project_dir = Path(cwd)
    claude_dir = project_dir / ".claude"

    if kill_switch_active(claude_dir):
        allow()

    if STAGING_RE.search(command):
        deny(
            "Коммит заблокирован: индексация и коммит в одной команде.\n\n"
            "Гейт — PreToolUse, он смотрит дерево ДО выполнения твоей команды. "
            "Всё, что ты добавишь этим же вызовом, для него ещё untracked, а "
            "`git diff` untracked-файлы не показывает: новый модуль на 300 "
            "строк посчитается как ноль изменённых строк, пройдёт порог "
            "тривиальности и уедет в коммит, не попав ни в одну линзу — и в "
            "их дифф он тоже не попал бы.\n\n"
            "Что сделать: выполни `git add ...` ОТДЕЛЬНОЙ командой, а потом "
            "`git commit` — тогда гейт и линзы увидят ровно то, что "
            "коммитится."
        )

    base = Review.base(cwd)

    # Через общий модуль, а не своим разбором `--numstat`: тот шёл мимо
    # `core.quotepath=false`, и путь с не-ASCII приезжал экранированным
    # (`"app/\320\277….py"`). Проверка `startswith("app/")` на таком пути не
    # срабатывает — строки файла не попадали бы в счёт, порог не набирался, и
    # ГЕЙТ ПРОПУСКАЛ БЫ ПРАВКУ БЕЗ РЕВЬЮ. Молча: ни отказа, ни следа.
    changed = Review.changed_files(cwd, base)
    changed_files = [path for _, _, path in changed]
    if not changed_files:
        allow()  # nothing to diff — let git report "nothing to commit" itself

    total_app_lines = sum(
        added + deleted
        for added, deleted, path in changed
        if path.startswith("app/") and path.endswith(".py")
    )
    if total_app_lines < TRIVIAL_LINE_THRESHOLD:
        allow()

    diff_hash = Review.hash(cwd, base)

    output_dir = Review.output_dir(cwd)
    passed, problems = reviews_complete(output_dir, diff_hash)
    if passed:
        allow()

    # Deny reason is deliberately pointer-only (hash/cwd/file list), never the
    # diff or prompt text itself — each reviewing subagent fetches its own
    # context (its pack, review_prompt.md, anything else it judges relevant)
    # via its own tool calls. That's cheap input for the subagent; embedding it
    # here would mean the orchestrating agent re-emitting large content as its
    # own (much pricier) output, once per subagent spawned.
    reason = (
        "Коммит заблокирован pre-commit review gate: нужны все пять свежих "
        "CLEAN по этому diff'у.\n\n"
        "Не хватает:\n  " + "\n  ".join(problems) + "\n\n"
        "Что сделать:\n"
        "1. Собери общий пакет: `make review-pack`. Он кладёт весь дифф с "
        f"окружением в `{Review.pack(output_dir)}` и заводит пять журналов.\n"
        f"2. Запусти {LENS_COUNT} независимых агентов; при нехватке слотов "
        "запускай их волнами, сохраняя снимок кода неизменным до конца круга. "
        'В Claude Code используй Agent с subagent_type: "review-lens"; '
        "в Codex — доступный инструмент делегирования. "
        f"Это {LENS_COUNT} разных линз по одному проходу: каждому дай "
        f"путь к репозиторию `{cwd}`, ссылку на .claude/hooks/review_prompt.md, "
        "номер линзы. Дифф, CLAUDE.md и прочее каждый читает "
        "сам — не вставляй их в промпт текстом. Отдельной строкой скажи, что "
        "записать вердикт через .claude/hooks/lens_verdict.py — часть "
        "поручения: у сабагента в транскрипте нет ни одного хода пользователя, "
        "и разрешение на действие он может взять только из промпта, которым "
        "его запустили.\n"
        f"3. Для допуска нужны все {LENS_COUNT} свежих CLEAN одного хэша. "
        "Пропущенная или грязная линза не засчитывается.\n"
        "4. Есть находки — чини, собери общий пакет и заново запусти все пять "
        "линз. Находка ошибочна — объясни это пользователю и создай "
        ".claude/.review-gate-disabled, обязательно и явно сказав, что коммит "
        f"уходит без гейта и почему. Живёт {KILL_SWITCH_TTL_SECONDS // 60} "
        "минут от создания, дальше отвалится сам.\n"
        f"5. Раундов не больше {MAX_ROUNDS}. Раунд, где не пришло ни одной "
        "находки выше планки, — последний: дальше это уже не сходимость, а "
        "шум, и решать по остатку должен пользователь, а не цикл.\n\n"
        f"Изменённые файлы: {', '.join(changed_files)}"
    )
    deny(reason)


if __name__ == "__main__":
    # This hook fires on every shell call, not just git commit — so failures
    # while we still don't know what command this is (bad JSON, unexpected
    # payload shape) must stay silent, not deny with a commit-flavored error
    # message about a `pytest`/`ls`/whatever call that was never a commit.
    #
    # ОБА шелла обязательны. Гейт долго висел только на Bash, а на Windows
    # агент коммитил через PowerShell — и целая фича уехала в master, ни разу
    # не пройдя ревью. Добавляете новый инструмент, умеющий выполнять команды, —
    # добавьте его и сюда, и в matcher в .claude/settings.json.
    try:
        # Читаем БАЙТЫ и декодируем UTF-8 сами: протокол хуков — UTF-8, а
        # `json.load(sys.stdin)` берёт кодировку локали. На Windows это cp1251,
        # и путь проекта с кириллицей (`C:\Users\Иван\...`) приезжает битым —
        # либо `git -C <мусор>` на каждом коммите, либо исключение, которое
        # ловит `except Exception` ниже и МОЛЧА разрешает коммит.
        _payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        if _payload.get("tool_name") not in SHELL_TOOLS:
            sys.exit(0)
        _command = _payload.get("tool_input", {}).get("command", "")
        if not is_commit_command(_command):
            sys.exit(0)
    except SystemExit:
        raise
    except Exception:
        sys.exit(0)

    # From here on the command is confirmed to be a git commit, so an
    # internal bug is worth the agent's attention (it means the gate ran
    # zero real checks) — surfaced as a deny with diagnostics rather than
    # swallowed. Still can't create a permanent deadlock: the kill switch
    # mentioned below bypasses this branch too.
    try:
        run_commit_gate(_payload, _command)
    except Exception as exc:
        deny(
            "Pre-commit review gate упал с внутренней ошибкой вместо того, чтобы "
            "решить allow/deny — это баг в самом хуке (.claude/hooks/review_gate.py), "
            "не в твоём diff'е:\n\n"
            f"{type(exc).__name__}: {exc}\n\n"
            "Что сделать:\n"
            "1. Разберись, в чём баг, и почини review_gate.py.\n"
            "2. Собери общий пакет (`make review-pack`) и прогони все пять линз "
            "(.claude/hooks/review_prompt.md) на свой фикс "
            "— именно на правку самого гейта, даже если TRIVIAL_LINE_THRESHOLD его "
            "формально не потребует (правки этого файла — high-stakes).\n"
            "3. Повтори `git commit`.\n\n"
            "Если чинить сейчас некогда — создай .claude/.review-gate-disabled и "
            "обязательно скажи об этом пользователю, чтобы сломанный хук не "
            f"блокировал несвязанные коммиты (действует {KILL_SWITCH_TTL_SECONDS // 60} "
            "минут от создания, дальше отвалится само)."
        )
