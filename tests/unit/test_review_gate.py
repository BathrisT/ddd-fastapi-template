"""Проверка допуска к commit реальным hook-процессом."""

import json

import pytest

from tests.unit.review_fixtures import ReviewRepo, fixture_review_repo  # noqa: F401


def denied(repo: ReviewRepo) -> str:
    record = json.loads(repo.gate())["hookSpecificOutput"]
    assert record["permissionDecision"] == "deny"
    return record["permissionDecisionReason"]


def test_five_clean_lenses_allow_commit(review_repo: ReviewRepo) -> None:
    review_repo.clean()
    assert review_repo.gate() == ""
    assert sorted(path.name for path in review_repo.output.glob(".review-pack*.md")) == [
        ".review-pack.md"
    ]
    assert len(list((review_repo.path / ".claude").glob(".review-lens-*.notes.md"))) == 5
    assert not list(review_repo.output.glob(".review-lens-*.notes.md"))


@pytest.mark.parametrize("fault", ["missing", "dirty", "stale", "mismatched", "old-format"])
def test_each_lens_must_be_fresh_clean_and_correctly_identified(
    review_repo: ReviewRepo, fault: str
) -> None:
    review_repo.clean()
    path = review_repo.output / ".review-lens-5.md"
    original = path.read_text(encoding="utf-8")
    if fault == "missing":
        path.unlink()
    elif fault == "dirty":
        result = review_repo.verdict(5, 1)
        assert result.returncode == 0, result.stderr
    elif fault == "stale":
        review_repo.change_code(" + 1")
    elif fault == "mismatched":
        path.write_text(original.replace("lens: 5", "lens: 4"), encoding="utf-8")
    else:
        path.write_text(
            f"lens: 5\ncopy: 1\nreviewed_hash: {review_repo.digest()}\nverdict: CLEAN\n",
            encoding="utf-8",
        )
    assert ".review-lens-5.md" in denied(review_repo)


def test_legacy_artifacts_in_claude_do_not_allow_commit(review_repo: ReviewRepo) -> None:
    digest = review_repo.digest()
    for lens in range(1, 4):
        for copy in range(1, 4):
            review_repo.write(
                f".claude/.review-lens-{lens}-{copy}.md",
                f"lens: {lens}\ncopy: {copy}\nreviewed_hash: {digest}\nverdict: CLEAN\n",
            )
    assert ".review-lens-5.md" in denied(review_repo)


@pytest.mark.parametrize("lens", [0, 6, -1])
def test_verdict_rejects_lens_outside_five_roles(review_repo: ReviewRepo, lens: int) -> None:
    review_repo.pack()
    assert review_repo.verdict(lens).returncode == 2


def test_verdict_rejects_removed_copy_argument(review_repo: ReviewRepo) -> None:
    review_repo.pack()
    result = review_repo.hook("lens_verdict.py", "--lens", "1", "--copy", "1", "--findings", "0")
    assert result.returncode == 2


def test_pack_verdict_and_current_hash_agree(review_repo: ReviewRepo) -> None:
    review_repo.pack()
    digest = review_repo.digest()
    pack = (review_repo.output / ".review-pack.md").read_text(encoding="utf-8")
    assert f"hash: {digest}\n" in pack
    result = review_repo.verdict(5)
    assert result.returncode == 0, result.stderr
    record = (review_repo.output / ".review-lens-5.md").read_text(encoding="utf-8")
    assert f"reviewed_hash: {digest}\n" in record
    review_repo.change_code(" + 2")
    assert review_repo.verdict(5).returncode == 2


def test_notes_use_claude_and_preserve_dated_pack_and_verdict(review_repo: ReviewRepo) -> None:
    review_repo.pack()
    result = review_repo.hook(
        "lens_note.py",
        "--cwd",
        str(review_repo.path),
        "--lens",
        "5",
        "--round",
        "2",
        "--ref",
        "app/example.py:1",
        "--note",
        "examined and deferred",
    )
    assert result.returncode == 0, result.stderr
    journals = review_repo.path / ".claude"
    fifth = journals / ".review-lens-5.notes.md"
    assert "app/example.py:1" in fifth.read_text(encoding="utf-8")
    assert "app/example.py:1" not in (journals / ".review-lens-1.notes.md").read_text(
        encoding="utf-8"
    )
    assert not list(review_repo.output.glob(".review-lens-*.notes.md"))
    assert (review_repo.output / ".review-pack.md").is_file()
    verdict = review_repo.verdict(5)
    assert verdict.returncode == 0, verdict.stderr
    assert (review_repo.output / ".review-lens-5.md").is_file()
    assert not (journals / ".review-lens-5.md").exists()


def test_pack_refuses_untracked_files(review_repo: ReviewRepo) -> None:
    review_repo.write("untracked.py", "unseen = True\n")
    result = review_repo.hook("build_pack.py", str(review_repo.path))
    assert result.returncode == 2
    assert not (review_repo.output / ".review-pack.md").exists()


def test_noncommit_and_small_app_diff_stay_silent(review_repo: ReviewRepo) -> None:
    assert review_repo.gate("git status") == ""
    review_repo.write("app/example.py", "original = 2\n")
    assert review_repo.gate() == ""


def test_kill_switch_expires_and_never_allows_coauthor(review_repo: ReviewRepo) -> None:
    review_repo.age_kill_switch(0)
    assert review_repo.gate() == ""
    assert "Co-Authored-By" in review_repo.gate('git commit -m "Co-Authored-By: Example"')
    review_repo.age_kill_switch(3601)
    denied(review_repo)
