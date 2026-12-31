"""Running reviews in the live snapshot and fast report under interface 16."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from snodo.infrastructure import cloud_liveness, review_runs
from snodo.infrastructure.cloud_lease import CloudLease
from snodo.infrastructure.liveness_join import wire_for_lease
from snodo.infrastructure.liveness_now_report import build_now_report

NOW = "2026-12-31T10:00:00+00:00"


@pytest.fixture
def home(tmp_path: Path, monkeypatch):
    directory = tmp_path / "home"
    directory.mkdir()
    monkeypatch.setattr(review_runs, "resolve_home", lambda: directory)
    monkeypatch.setattr(cloud_liveness, "resolve_home", lambda: directory)
    return directory


@pytest.fixture
def repo(tmp_path: Path):
    directory = tmp_path / "repository"
    directory.mkdir()
    (directory / ".snodo").mkdir()
    return directory


def _write_recon(root: Path, recon_id: str = "rec_live") -> None:
    recon = root / ".snodo" / "recons" / recon_id
    recon.mkdir(parents=True)
    (recon / "state.json").write_text(json.dumps({
        "recon_id": recon_id,
        "query": "question",
        "status": "running",
        "created_at": time.time(),
        "pid": os.getpid(),
        "agents": [["model-r"]],
    }), encoding="utf-8")


def _start_review(
    repo: Path,
    *,
    review_id: str | None = None,
    models: list[dict] | None = None,
    pid: int | None = None,
    ci: bool = False,
    base: str = "a" * 40,
    head: str = "b" * 40,
) -> dict:
    kwargs = {
        "models": models or [
            {"model": "model-a", "steps": 2, "answered": False},
            {"model": "model-b", "steps": 1, "answered": True},
        ],
        "now": NOW,
        "ci": ci,
        "base": base,
        "head": head,
    }
    if review_id is not None:
        kwargs["review_id"] = review_id
    if pid is not None:
        kwargs["pid"] = pid
    return review_runs.start_review_run(repo, **kwargs)


def _snapshot(repo: Path, home: Path) -> dict:
    with patch.object(cloud_liveness, "resolve_home", lambda: home):
        snapshot = cloud_liveness.build_liveness_snapshot("sess_test", str(repo))
    assert snapshot is not None
    return snapshot


def _fast(repo: Path, interface_version: int) -> dict:
    return build_now_report(
        "sess_test", repo, now=time.time(), interface_version=interface_version,
    )


def test_version_16_snapshot_and_fast_report_carry_the_review_after_recons(home, repo):
    _write_recon(repo)
    record = _start_review(repo, ci=True)
    snapshot = _snapshot(repo, home)

    body = wire_for_lease(snapshot, 16)

    assert [entry["id"] for entry in body["recons"]] == ["rec_live", record["id"]]
    assert "kind" not in body["recons"][0]
    review_entry = body["recons"][1]
    # The example shape of the interface 16 document, with every field.
    expected_snapshot_entry = {
        "id": record["id"],
        "kind": "review",
        "started_at": NOW,
        "agent_count": 2,
        "base": "aaaaaaa",
        "head": "bbbbbbb",
        "origin": "ci",
        "agents": [
            {
                "lane": 0,
                "model": "model-a",
                "turns": 2,
                "last_event": "tool_turn",
                "last_tool": None,
                "last_activity_at": None,
            },
            {
                "lane": 1,
                "model": "model-b",
                "turns": 1,
                "last_event": "finish",
                "last_tool": None,
                "last_activity_at": None,
            },
        ],
    }
    assert review_entry == expected_snapshot_entry

    report = _fast(repo, 16)
    assert [entry["id"] for entry in report["recons"]] == ["rec_live", record["id"]]
    assert "kind" not in report["recons"][0]
    assert report["recons"][1] == {
        "id": record["id"],
        "kind": "review",
        "started_at": NOW,
        "agents": [{"lane": 0, "model": "model-a"}],
    }


def test_version_15_snapshot_and_fast_report_have_no_review_entry(home, repo):
    _write_recon(repo)
    record = _start_review(repo)
    snapshot = _snapshot(repo, home)

    body = wire_for_lease(snapshot, 15)
    report = _fast(repo, 15)

    assert [entry["id"] for entry in body["recons"]] == ["rec_live"]
    assert record["id"] not in json.dumps(body)
    assert all(entry.get("kind") != "review" for entry in body["recons"])
    assert [entry["id"] for entry in report["recons"]] == ["rec_live"]
    assert record["id"] not in json.dumps(report)
    assert all(entry.get("kind") != "review" for entry in report["recons"])


def test_a_running_review_keeps_the_snapshot_alive_only_from_16(home, repo):
    record = _start_review(repo)
    snapshot = _snapshot(repo, home)

    body_15 = wire_for_lease(snapshot, 15)
    body_16 = wire_for_lease(snapshot, 16)

    assert record["id"] not in json.dumps(body_15)
    assert all(entry.get("kind") != "review" for entry in body_15["recons"])
    assert not cloud_liveness._snapshot_is_live(body_15)
    assert [entry["id"] for entry in body_16["recons"]] == [record["id"]]
    assert cloud_liveness._snapshot_is_live(body_16)

    # A review-only project posts under a v16 lease and arms the floor.
    floors: list[tuple] = []
    posts: list[dict] = []

    def post(_url, **kwargs):
        posts.append(json.loads(kwargs["content"]))
        return type("R", (), {"status_code": 204, "text": ""})()

    lease = CloudLease("ls_v16", "tok", time.time() + 3600, interface_version=16)
    config = {"cloud": {"sync_enabled": True, "api_key": "k"}}
    with patch("snodo.config.ConfigManager") as manager, \
            patch.object(cloud_liveness, "_schedule_floor",
                         lambda *args, **kwargs: floors.append(args)), \
            patch.object(cloud_liveness, "push_pending_events", lambda *a, **k: None), \
            patch("snodo.infrastructure.cloud_lease.get_admission_lease",
                  return_value=lease), \
            patch("httpx.post", post):
        manager.return_value.load.return_value = config
        cloud_liveness.reset_liveness_state()
        assert cloud_liveness.request_liveness_push("sess_test", str(repo))
        cloud_liveness.wait_for_pushes()

    assert len(posts) == 1
    assert [entry["id"] for entry in posts[0]["recons"]] == [record["id"]]
    assert len(floors) == 1


@pytest.mark.parametrize("version", [15, None])
def test_version_below_16_review_only_project_posts_nothing_and_arms_no_floor(
    home, repo, version,
):
    _start_review(repo)
    floors: list[tuple] = []
    posts: list[dict] = []

    def post(_url, **kwargs):
        posts.append(json.loads(kwargs["content"]))
        return type("R", (), {"status_code": 204, "text": ""})()

    lease = CloudLease("ls_v15", "tok", time.time() + 3600, interface_version=version)
    config = {"cloud": {"sync_enabled": True, "api_key": "k"}}
    with patch("snodo.config.ConfigManager") as manager, \
            patch.object(cloud_liveness, "_schedule_floor",
                         lambda *args, **kwargs: floors.append(args)), \
            patch.object(cloud_liveness, "push_pending_events", lambda *a, **k: None), \
            patch("snodo.infrastructure.cloud_lease.get_admission_lease",
                  return_value=lease), \
            patch("httpx.post", post):
        manager.return_value.load.return_value = config
        cloud_liveness.reset_liveness_state()
        assert cloud_liveness.request_liveness_push("sess_test", str(repo))
        cloud_liveness.wait_for_pushes()

    assert posts == []
    assert floors == []


def test_fast_report_omits_answered_models_and_keeps_their_lane_gap(home, repo):
    record = _start_review(repo, models=[
        {"model": "model-a", "steps": 1, "answered": True},
        {"model": "model-b", "steps": 0, "answered": False},
        {"model": "model-c", "steps": 3, "answered": False},
    ])

    report = _fast(repo, 16)

    review = next(entry for entry in report["recons"] if entry["id"] == record["id"])
    assert review["agents"] == [
        {"lane": 1, "model": "model-b"},
        {"lane": 2, "model": "model-c"},
    ]


def test_dead_review_and_unreadable_record_are_skipped(home, repo):
    alive = _start_review(repo, review_id="review_alive00001", pid=os.getpid())
    dead = _start_review(repo, review_id="review_dead000001", pid=424242)
    broken = home / "reviews" / "review_broken0001.json"
    broken.write_text("{not json", encoding="utf-8")
    original = review_runs.pid_alive
    with patch.object(review_runs, "pid_alive", lambda pid: pid != 424242):
        snapshot = _snapshot(repo, home)
        report = _fast(repo, 16)

    assert review_runs.pid_alive is original
    ids = [entry["id"] for entry in snapshot["recons"]]
    fast_ids = [entry["id"] for entry in report["recons"]]
    assert alive["id"] in ids and alive["id"] in fast_ids
    assert dead["id"] not in ids and dead["id"] not in fast_ids
    assert "review_broken0001" not in json.dumps(snapshot)
    assert "review_broken0001" not in json.dumps(report)


def test_no_repository_path_is_in_either_body(home, repo):
    record = _start_review(repo)
    snapshot = wire_for_lease(_snapshot(repo, home), 16)
    report = _fast(repo, 16)

    for body in (snapshot, report):
        encoded = json.dumps(body)
        assert str(repo) not in encoded
        assert str(home) not in encoded
        assert "project" not in json.dumps(
            next(entry for entry in body["recons"] if entry["id"] == record["id"]),
        )


def test_fast_report_reads_the_lease_version_when_none_is_passed(home, repo):
    record = _start_review(repo)
    lease_15 = CloudLease("ls_15", "tok", time.time() + 3600, interface_version=15)
    lease_16 = CloudLease("ls_16", "tok", time.time() + 3600, interface_version=16)

    with patch("snodo.infrastructure.cloud_lease.get_current_lease",
               return_value=lease_15):
        report_15 = build_now_report("sess_test", repo, now=time.time())
    with patch("snodo.infrastructure.cloud_lease.get_current_lease",
               return_value=lease_16):
        report_16 = build_now_report("sess_test", repo, now=time.time())

    assert record["id"] not in json.dumps(report_15)
    assert [entry["id"] for entry in report_16["recons"]] == [record["id"]]


def test_review_naming_a_pull_request_reports_the_number(home, repo):
    record = review_runs.start_review_run(
        repo, pull_request=2642, models=["model-a"], now=NOW, ci=False,
    )

    snapshot = _snapshot(repo, home)
    entry = next(entry for entry in snapshot["recons"] if entry["id"] == record["id"])

    assert entry["pull_request"] == 2642
    assert entry["origin"] == "local"
    assert "base" not in entry and "head" not in entry
