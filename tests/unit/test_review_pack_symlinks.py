"""Пакет ревью показывает цель символической ссылки, не разыменовывая её."""

import importlib
from pathlib import Path

import pytest

from tests.unit.review_fixtures import HOOKS, ReviewRepo, fixture_review_repo  # noqa: F401


@pytest.mark.parametrize("operation", ["add", "change", "delete", "rename", "regular-file"])
def test_pack_preserves_symlink_target_diff(review_repo: ReviewRepo, operation: str) -> None:
    review_repo.git("config", "core.symlinks", "false")
    review_repo.write(".agents", ".claude")
    blob = review_repo.git("hash-object", "-w", ".agents")
    review_repo.git("update-index", "--add", "--cacheinfo", f"120000,{blob},.agents")
    if operation != "add":
        review_repo.git("commit", "-qm", "symlink base")
        if operation == "change":
            review_repo.write(".agents", ".other-agents")
        elif operation == "delete":
            (review_repo.path / ".agents").unlink()
            review_repo.git("add", ".agents")
        elif operation == "rename":
            review_repo.git("mv", ".agents", ".other-link")
        else:
            review_repo.git("update-index", "--cacheinfo", f"100644,{blob},.agents")

    review_repo.pack()
    pack = (review_repo.output / ".review-pack.md").read_text(encoding="utf-8")
    assert ".claude" in pack
    if operation == "change":
        assert ".other-agents" in pack
    assert "цель до: .claude" in pack or "цель после: .claude" in pack


@pytest.mark.parametrize("target", [".claude", "CLAUDE.md", "missing-target"])
def test_section_reads_link_itself_before_testing_target(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, target: str
) -> None:
    monkeypatch.syspath_prepend(str(HOOKS))
    section = importlib.import_module("build_pack").Section
    link = tmp_path / ".agents"

    def forbidden(*args, **kwargs):
        pytest.fail("Ссылка не должна проверять или читать свою цель")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "is_symlink", lambda self: self == link)
        patch.setattr("os.readlink", lambda path: target)
        patch.setattr(Path, "exists", forbidden)
        patch.setattr(Path, "read_text", forbidden)
        contents = section.read(str(tmp_path), "", ".agents")
    assert contents == target
