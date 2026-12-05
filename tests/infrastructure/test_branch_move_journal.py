"""Tests for the persisted journal of snodo-owned branch moves."""

import subprocess
from concurrent.futures import ThreadPoolExecutor

from snodo.infrastructure import branch_move_journal as journal


def _repo(root):
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    return root


def test_records_and_looks_up_matching_move(tmp_path):
    root = _repo(tmp_path / "repo")
    journal.record_move(root, "main", "abc")
    assert journal.is_snodo_move(root, "main", "abc", 0)
    assert not journal.is_snodo_move(root, "main", "def", 0)
    assert not journal.is_snodo_move(root, "other", "abc", 0)
    assert not journal.is_snodo_move(root, "main", "abc", 10**12)


def test_missing_and_corrupt_journal_return_false(tmp_path):
    root = _repo(tmp_path / "repo")
    assert not journal.is_snodo_move(root, "main", "abc", 0)
    path = journal._journal_path(root)
    path.write_text('{"branch":\n', encoding="utf-8")
    assert not journal.is_snodo_move(root, "main", "abc", 0)


def test_trimming_keeps_newest_entries_and_is_bounded(tmp_path, monkeypatch):
    root = _repo(tmp_path / "repo")
    monkeypatch.setattr(journal, "_MAX_ENTRIES", 3)
    for index in range(5):
        journal.record_move(root, "main", str(index))
    assert not journal.is_snodo_move(root, "main", "1", 0)
    assert journal.is_snodo_move(root, "main", "2", 0)
    assert journal.is_snodo_move(root, "main", "4", 0)
    assert len(journal._journal_path(root).read_text().splitlines()) == 3


def _record(root, index):
    journal.record_move(root, "main", str(index))


def test_concurrent_writers_do_not_lose_entries(tmp_path):
    root = _repo(tmp_path / "repo")
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda i: _record(root, i), range(80)))
    assert all(journal.is_snodo_move(root, "main", str(i), 0) for i in range(80))
