"""Семантические исключения хэша на настоящем git diff."""

import pytest

from tests.unit.review_fixtures import ReviewRepo, fixture_review_repo  # noqa: F401


@pytest.mark.parametrize("name", ["guide.md", "UPPER.MD", "new.Md"])
def test_markdown_changes_preserve_existing_code_hash(review_repo: ReviewRepo, name: str) -> None:
    before = review_repo.digest()
    review_repo.write(name, "updated documentation\n")
    review_repo.git("add", name)
    assert review_repo.digest() == before


@pytest.mark.parametrize(
    ("source", "target"), [("guide.md", "guide.py"), ("app/example.py", "example.md")]
)
def test_rename_between_markdown_and_code_changes_hash(
    review_repo: ReviewRepo, source: str, target: str
) -> None:
    before = review_repo.digest()
    review_repo.git("mv", source, target)
    assert review_repo.digest() != before


@pytest.mark.parametrize("value", ["80.1", "90", "100.0"])
def test_coverage_increase_preserves_already_reviewed_code_hash(
    review_repo: ReviewRepo, value: str
) -> None:
    before = review_repo.digest()
    review_repo.write(".coverage-baseline", f"# measured coverage\n{value}\n")
    review_repo.git("add", ".coverage-baseline")
    assert review_repo.digest() == before
    review_repo.write("guide.md", "new documentation\n")
    assert review_repo.digest() == before
    review_repo.change_code(" + 1")
    assert review_repo.digest() != before


@pytest.mark.parametrize(
    "contents",
    [
        "# measured coverage\n79.9\n",
        "# measured coverage\nnan\n",
        "# measured coverage\ninf\n",
        "# measured coverage\n101\n",
        "# measured coverage\n-1\n",
        "# changed comment\n90\n",
        "# measured coverage\n90\nextra\n",
        "# measured coverage\n80.0  # inline\n",
        "# measured coverage\n80.00\n",
    ],
)
def test_coverage_other_changes_invalidate_hash(review_repo: ReviewRepo, contents: str) -> None:
    before = review_repo.digest()
    review_repo.write(".coverage-baseline", contents)
    assert review_repo.digest() != before


def test_baseline_deletion_and_creation_invalidate_hash(review_repo: ReviewRepo) -> None:
    before = review_repo.digest()
    (review_repo.path / ".coverage-baseline").unlink()
    assert review_repo.digest() != before
    review_repo.git("add", ".coverage-baseline")
    review_repo.git("commit", "-qm", "remove baseline")
    before = review_repo.digest()
    review_repo.write(".coverage-baseline", "# measured coverage\n90\n")
    review_repo.git("add", ".coverage-baseline")
    assert review_repo.digest() != before


def test_baseline_mode_change_invalidate_hash(review_repo: ReviewRepo) -> None:
    before = review_repo.digest()
    review_repo.write(".coverage-baseline", "# measured coverage\n90\n")
    review_repo.git("add", ".coverage-baseline")
    review_repo.git("update-index", "--chmod=+x", ".coverage-baseline")
    assert review_repo.digest() != before


def test_baseline_type_change_cannot_be_exempted(review_repo: ReviewRepo) -> None:
    before = review_repo.digest()
    review_repo.git("config", "core.symlinks", "false")
    review_repo.write(".coverage-baseline", "# measured coverage\n90\n")
    blob = review_repo.git("hash-object", "-w", ".coverage-baseline")
    review_repo.git("update-index", "--cacheinfo", f"120000,{blob},.coverage-baseline")
    assert review_repo.digest() != before


def test_different_binary_payloads_change_hash(review_repo: ReviewRepo) -> None:
    path = review_repo.path / "data.bin"
    path.write_bytes(b"\x00\xfffirst")
    review_repo.git("add", "data.bin")
    first = review_repo.digest()
    path.write_bytes(b"\x00\xfesecond")
    assert review_repo.digest() != first


def test_non_utf8_text_payloads_remain_distinct(review_repo: ReviewRepo) -> None:
    path = review_repo.path / "data.txt"
    path.write_bytes(b"first = '\xff'\n")
    review_repo.git("add", "data.txt")
    first = review_repo.digest()
    path.write_bytes(b"first = '\xfe'\n")
    assert review_repo.digest() != first


def test_crlf_normalization_preserves_reviewed_hash(review_repo: ReviewRepo) -> None:
    before = review_repo.digest()
    path = review_repo.path / "app/example.py"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert review_repo.digest() == before
    review_repo.write(".coverage-baseline", "# measured coverage\r\n90\r\n")
    assert review_repo.digest() == before


def test_code_change_after_reviews_requires_all_lenses_again(review_repo: ReviewRepo) -> None:
    review_repo.clean()
    review_repo.change_code(" + 1")
    review_repo.pack()
    result = review_repo.verdict(1)
    assert result.returncode == 0, result.stderr
    reason = review_repo.gate()
    assert reason
    for lens in range(2, 6):
        assert f".review-lens-{lens}.md" in reason


def test_coverage_increase_keeps_all_five_reviews_valid(review_repo: ReviewRepo) -> None:
    review_repo.clean()
    review_repo.write(".coverage-baseline", "# measured coverage\n90\n")
    review_repo.write("guide.md", "updated\n")
    assert review_repo.gate() == ""


@pytest.mark.parametrize(("base_change", "same_hash"), [("code", False), ("markdown", True)])
def test_hash_tracks_changed_file_base_without_binding_markdown_commits(
    review_repo: ReviewRepo, base_change: str, same_hash: bool
) -> None:
    base_code = "".join(f"value_{i} = {i}\n" for i in range(60)) + "policy = True\n"
    review_repo.write("app/example.py", base_code)
    review_repo.git("add", "app/example.py")
    review_repo.git("commit", "-qm", "long code base")
    review_repo.write("app/example.py", base_code.replace("value_0 = 0\n", "value_0 = 1\n"))
    before = review_repo.digest()

    review_repo.write("app/example.py", base_code)
    if base_change == "code":
        base_code = base_code.replace("policy = True\n", "policy = False\n")
        review_repo.write("app/example.py", base_code)
        review_repo.git("add", "app/example.py")
    else:
        review_repo.write("guide.md", "updated documentation\n")
        review_repo.git("add", "guide.md")
    review_repo.git("commit", "-qm", "change only selected base content")

    review_repo.write("app/example.py", base_code.replace("value_0 = 0\n", "value_0 = 1\n"))
    assert (review_repo.digest() == before) is same_hash


def test_coverage_exemption_compares_to_git_base_not_previous_review(
    review_repo: ReviewRepo,
) -> None:
    before = review_repo.digest()
    review_repo.write(".coverage-baseline", "# measured coverage\n90\n")
    assert review_repo.digest() == before
    review_repo.write(".coverage-baseline", "# measured coverage\n85\n")
    assert review_repo.digest() == before
