"""Tests for the read-only plan detail view."""

import json
import subprocess

import pytest
import yaml

from snodo.web.plan_detail import build_plan_detail


def write_plan(tmp_path, *, archive=False, intent_ref=None):
    directory = tmp_path / ".snodo" / ("plans-archive" if archive else "plans") / "example"
    directory.mkdir(parents=True)
    (directory / "plan.yml").write_text(yaml.safe_dump({
        "name": "example", "intent": "Build it", "intent_ref": intent_ref,
        "waves": [{"id": 1, "tasks": ["a", "b"]},
                  {"id": 2, "depends_on": [1], "tasks": ["c"]}],
    }), encoding="utf-8")
    return directory


def test_complete_plan(tmp_path):
    directory = write_plan(tmp_path, intent_ref="int_123abc")
    intents = tmp_path / ".snodo" / "intents" / "int_123abc"
    intents.mkdir(parents=True)
    (intents / "intent.json").write_text(json.dumps({"id": "int_123abc", "text": "Recorded intent"}))
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                    "commit", "--allow-empty", "-qm", "initial"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "branch", "integration"], check=True)
    (directory / "status.json").write_text(json.dumps({
        "tasks": {"a": "done", "b": {"status": "running"}},
        "integration": {"branch": "integration", "base_branch": "main", "base_sha": "abc"},
    }))
    assert build_plan_detail(tmp_path, "example") == {
        "name": "example", "intent": "Build it", "intent_ref": "int_123abc",
        "intent_text": "Recorded intent", "delivery": "in_main",
        "integration": {"branch": "integration", "base_branch": "main", "base_sha": "abc"},
        "waves": [{"id": 1, "depends_on": [], "tasks": ["a", "b"]},
                  {"id": 2, "depends_on": [1], "tasks": ["c"]}],
        "tasks": {"a": {"status": "done", "wave": 1}, "b": {"status": "running", "wave": 1},
                  "c": {"status": "pending", "wave": 2}},
    }


@pytest.mark.parametrize("name", ["../example", ".hidden", "a..b", "missing", "x/y"])
def test_unsafe_or_unknown(tmp_path, name):
    assert build_plan_detail(tmp_path, name) is None


def test_missing_status_and_unknown_intent(tmp_path):
    write_plan(tmp_path, intent_ref="int_000000")
    detail = build_plan_detail(tmp_path, "example")
    assert detail["intent_text"] is None
    assert detail["integration"] == {"branch": None, "base_branch": None, "base_sha": None}
    assert detail["delivery"] == "no_branch"
    assert all(task["status"] == "pending" for task in detail["tasks"].values())


def test_archive_and_live_precedence(tmp_path):
    archive = write_plan(tmp_path, archive=True)
    assert build_plan_detail(tmp_path, "example")["intent"] == "Build it"
    live = write_plan(tmp_path)
    (live / "plan.yml").write_text("intent: Live\nwaves: []\n")
    assert build_plan_detail(tmp_path, "example")["intent"] == "Live"
    assert archive.is_dir()


def test_unreadable_and_malformed_files(tmp_path):
    directory = write_plan(tmp_path)
    (directory / "plan.yml").write_text("waves: [invalid\n")
    (directory / "status.json").write_text("not json")
    detail = build_plan_detail(tmp_path, "example")
    assert detail["intent"] == ""
    assert detail["waves"] == []
    assert detail["tasks"] == {}


def test_symlinked_plan_and_files_do_not_escape(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "plan.yml").write_text("intent: secret")
    plans = tmp_path / ".snodo" / "plans"
    plans.mkdir(parents=True)
    (plans / "example").symlink_to(outside, target_is_directory=True)
    assert build_plan_detail(tmp_path, "example") is None
    (plans / "example").unlink()
    (plans / "example").mkdir()
    (plans / "example" / "plan.yml").symlink_to(outside / "plan.yml")
    assert build_plan_detail(tmp_path, "example")["intent"] == ""
