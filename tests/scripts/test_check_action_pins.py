from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts import check_action_pins as checker

SHA1 = "a" * 40
SHA2 = "b" * 40


def setup_files(tmp_path: Path, *uses: str) -> None:
    workflows = tmp_path / ".github/workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text("jobs:\n  test:\n    steps:\n" + "".join(f"      - uses: {ref}\n" for ref in uses))


def test_all_resolve_once_per_repository(tmp_path, monkeypatch):
    setup_files(tmp_path, f"owner/repo@{SHA1}", f"owner/repo@{SHA2}")
    calls = []
    def fake(repository, shas):
        calls.append((repository, shas))
        return set()
    monkeypatch.setattr(checker, "verify_repository", fake)
    errors, skipped, failure = checker.check(tmp_path)
    assert (errors, skipped, failure) == ([], 0, None)
    assert calls == [("owner/repo", {SHA1, SHA2})]


def test_mistyped_sha_reports_file_and_line(tmp_path, monkeypatch):
    setup_files(tmp_path, f"owner/repo@{SHA1}")
    monkeypatch.setattr(checker, "verify_repository", lambda repo, shas: shas)
    errors, _, failure = checker.check(tmp_path)
    assert failure is None
    assert errors == [f".github/workflows/ci.yml:4: unresolved action pin owner/repo@{SHA1}"]


def test_sha_not_ref_tip_fetches(tmp_path, monkeypatch):
    calls = []
    class Result:
        stdout = ""
    def run(args, **kwargs):
        calls.append(args)
        if args[1] == "ls-remote":
            return Result()
        if "fetch" in args:
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 0, "", "")
    monkeypatch.setattr(checker.subprocess, "run", run)
    assert checker.verify_repository("owner/repo", {SHA1}) == set()
    assert sum("fetch" in call for call in calls) == 1


def test_tag_pinned_and_local_references_skipped(tmp_path, monkeypatch):
    setup_files(tmp_path, "owner/repo@v4", "./local-action", "docker://image:tag")
    monkeypatch.setattr(checker, "verify_repository", lambda *args: pytest.fail("no SHA refs expected"))
    errors, skipped, failure = checker.check(tmp_path)
    assert errors == [] and skipped == 3 and failure is None


def test_network_failure_is_could_not_run(tmp_path, monkeypatch):
    setup_files(tmp_path, f"owner/repo@{SHA1}")
    def fail(*args, **kwargs):
        raise subprocess.CalledProcessError(128, args[0], stderr="network down")
    monkeypatch.setattr(checker.subprocess, "run", fail)
    errors, _, failure = checker.check(tmp_path)
    assert errors == []
    assert failure and "could not run" in failure.lower()
    assert "pin" not in failure.lower() or "wrong" not in failure.lower()
