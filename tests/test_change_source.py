"""Reading a change from git refs or a pull request, with real git repositories."""

import json
import subprocess

import pytest

from snodo.change_source import (
    ChangeError,
    read_change,
    read_change_from_pull_request,
    read_change_from_refs,
)


def _git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def _repository(tmp_path, name="repo"):
    root = tmp_path / name
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@t.co")
    _git(root, "config", "user.name", "Test")
    (root / "a.txt").write_text("base\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "base")
    base = _git(root, "rev-parse", "HEAD")
    (root / "a.txt").write_text("changed\n")
    (root / "b.txt").write_text("new\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "head")
    head = _git(root, "rev-parse", "HEAD")
    return root, base, head


class _Provider:
    def __init__(self, base, head, discussion):
        self.base = base
        self.head = head
        self.discussion = discussion
        self.resolved = []
        self.discussed = []

    def resolve_change_request_refs(self, number):
        self.resolved.append(number)
        return self.base, self.head

    def read_change_request_discussion(self, number):
        self.discussed.append(number)
        if isinstance(self.discussion, Exception):
            raise self.discussion
        return self.discussion


def test_reads_change_from_two_refs(tmp_path):
    root, base, head = _repository(tmp_path)

    change = read_change_from_refs(root, base, head)

    assert change.base_commit == base
    assert change.head_commit == head
    assert "changed" in change.diff
    assert change.changed_files == ("a.txt", "b.txt")
    assert change.files == ["a.txt", "b.txt"]
    assert change.number is None
    assert change.title is None
    assert change.description is None


def test_diff_starts_at_the_point_where_the_branches_parted(tmp_path):
    root, base, _ = _repository(tmp_path)
    _git(root, "checkout", "-qb", "feature", base)
    (root / "feature.txt").write_text("feature\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "feature")
    feature = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "-")
    (root / "main.txt").write_text("main\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "main")
    main = _git(root, "rev-parse", "HEAD")

    change = read_change(root, base=main, head=feature)

    assert "feature.txt" in change.changed_files
    assert "main.txt" not in change.changed_files
    assert "main.txt" not in change.diff


def test_reads_pull_request_with_title_and_description(tmp_path):
    root, base, head = _repository(tmp_path)
    provider = _Provider(
        base, head,
        json.dumps({
            "title": "Add a feature",
            "description": "It explains the change.",
            "comments": [],
        }),
    )

    change = read_change_from_pull_request(root, 17, provider)

    assert change.number == 17
    assert change.title == "Add a feature"
    assert change.description == "It explains the change."
    assert change.base_commit == base
    assert change.head_commit == head
    assert "changed" in change.diff
    assert change.changed_files == ("a.txt", "b.txt")
    assert provider.resolved == ["17"]
    assert provider.discussed == ["17"]


def test_provider_without_description_still_reads_change(tmp_path):
    root, base, head = _repository(tmp_path)
    provider = _Provider(
        base, head,
        json.dumps({"title": "A title only", "comments": []}),
    )

    change = read_change(root, change_request=23, provider=provider)

    assert change.number == 23
    assert change.title == "A title only"
    assert change.description is None
    assert change.diff
    assert change.changed_files


def test_unreadable_discussion_still_reads_change(tmp_path):
    root, base, head = _repository(tmp_path)
    provider = _Provider(base, head, RuntimeError("discussion unavailable"))

    change = read_change(root, change_request=9, provider=provider)

    assert change.title is None
    assert change.description is None
    assert change.base_commit == base
    assert change.head_commit == head
    assert "changed" in change.diff


def test_repository_without_snodo_is_read_from_cwd(tmp_path, monkeypatch):
    root, base, head = _repository(tmp_path)
    assert not (root / ".snodo").exists()
    monkeypatch.chdir(root)

    change = read_change(base=base, head=head)

    assert change.base_commit == base
    assert change.head_commit == head
    assert change.changed_files == ("a.txt", "b.txt")


def test_missing_commit_names_full_history_and_fetch_depth(tmp_path):
    root, base, _ = _repository(tmp_path)

    with pytest.raises(ChangeError) as error:
        read_change(root, base=base, head="missing-commit")

    message = str(error.value)
    assert "full history" in message
    assert "fetch-depth: 0" in message


def test_empty_change_is_an_error(tmp_path):
    root, base, _ = _repository(tmp_path)

    with pytest.raises(ChangeError, match="No changes found between"):
        read_change(root, base=base, head=base)
