"""Компактный настоящий Git-репозиторий для запуска review hooks."""

import json
import os
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

import pytest

HOOKS = Path(__file__).resolve().parents[2] / ".claude" / "hooks"


class ReviewRepo:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.git("init", "-q")
        self.git("config", "user.name", "Review tests")
        self.git("config", "user.email", "review@example.invalid")
        self.git("config", "core.autocrlf", "false")
        self.git("config", "core.hooksPath", ".no-hooks")
        self.write(".gitignore", ".scratchpad/\n.claude/\n")
        self.write("app/example.py", "original = 1\n")
        self.write("guide.md", "original\n")
        self.write("UPPER.MD", "original uppercase\n")
        self.write(".coverage-baseline", "# measured coverage\n80.0\n")
        self.git("add", ".")
        self.git("commit", "-qm", "fixture base")
        self.change_code()

    @property
    def output(self) -> Path:
        return (
            self.path / ".scratchpad" / datetime.now().astimezone().strftime("%Y-%m-%d") / "review"
        )

    def write(self, name: str, text: str) -> Path:
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def change_code(self, suffix: str = "") -> None:
        self.write("app/example.py", "".join(f"value_{i} = {i}{suffix}\n" for i in range(25)))

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(self.path), *args],
            check=True,
            capture_output=True,
            encoding="utf-8",
        ).stdout.strip()

    def hook(
        self, name: str, *args: str, payload: dict | None = None
    ) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-B", "-S", "-E", "-X", "utf8", str(HOOKS / name), *args],
            cwd=self.path,
            input=json.dumps(payload) if payload is not None else None,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )

    def digest(self) -> str:
        result = self.hook("_review.py", "hash", str(self.path))
        assert result.returncode == 0, result.stderr
        return result.stdout.strip()

    def pack(self) -> None:
        result = self.hook("build_pack.py", str(self.path))
        assert result.returncode == 0, result.stderr

    def verdict(self, lens: int, findings: int = 0) -> subprocess.CompletedProcess:
        return self.hook(
            "lens_verdict.py",
            "--cwd",
            str(self.path),
            "--lens",
            str(lens),
            "--findings",
            str(findings),
        )

    def clean(self) -> None:
        self.pack()
        for lens in range(1, 6):
            result = self.verdict(lens)
            assert result.returncode == 0, result.stderr

    def gate(self, command: str = 'git commit -m "example"') -> str:
        result = self.hook(
            "review_gate.py",
            payload={
                "tool_name": "PowerShell",
                "cwd": str(self.path),
                "tool_input": {"command": command},
            },
        )
        assert result.returncode == 0, result.stderr
        return result.stdout

    def age_kill_switch(self, seconds: int) -> None:
        path = self.write(".claude/.review-gate-disabled", "")
        stamp = path.stat().st_mtime - seconds
        os.utime(path, (stamp, stamp))


def remove_readonly(function: Callable, path: str, exception: BaseException) -> None:
    if not isinstance(exception, PermissionError):
        raise exception
    Path(path).chmod(stat.S_IWRITE)
    function(path)


@pytest.fixture(name="review_repo")
def fixture_review_repo(tmp_path: Path) -> Iterator[ReviewRepo]:
    yield ReviewRepo(tmp_path)
    shutil.rmtree(tmp_path, onexc=remove_readonly)
