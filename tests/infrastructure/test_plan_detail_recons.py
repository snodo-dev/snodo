"""The plan detail carries the planning recons through an optional key."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import yaml

from snodo.infrastructure import plan_detail
from snodo.infrastructure.plan_detail_payload import (
    build_plan_detail_payload,
    plan_detail_digest,
)

INTENT_ID = "int_abcdef"
INTENT_CREATED_AT = "2026-01-01T00:00:00+00:00"
INTENT_EPOCH = datetime.fromisoformat(INTENT_CREATED_AT).astimezone(UTC).timestamp()


def _write_plan(project: Path, *, intent_ref: str | None = INTENT_ID,
                intent_created_at: str | None = INTENT_CREATED_AT) -> Path:
    directory = project / ".snodo" / "plans" / "example"
    directory.mkdir(parents=True)
    (directory / "plan.yml").write_text(yaml.safe_dump({
        "name": "example",
        "intent": "Build it",
        "intent_ref": intent_ref,
        "waves": [{"id": 1, "tasks": ["a"]}],
    }), encoding="utf-8")
    (directory / "status.json").write_text(json.dumps({"tasks": {"a": "pending"}}), encoding="utf-8")
    if intent_ref is not None and intent_ref != "int_000000":
        intent_dir = project / ".snodo" / "intents" / intent_ref
        intent_dir.mkdir(parents=True, exist_ok=True)
        record = {"id": intent_ref, "text": "Build it"}
        if intent_created_at is not None:
            record["created_at"] = intent_created_at
        (intent_dir / "intent.json").write_text(json.dumps(record), encoding="utf-8")
    return directory


def _write_recon(project: Path, name: str, *, created_at, status: str = "complete",
                 completed_at=None, agents: list | None = None,
                 results: object = None, query: str = "SECRET QUERY TEXT") -> Path:
    folder = project / ".snodo" / "recons" / name
    folder.mkdir(parents=True, exist_ok=True)
    state = {
        "recon_id": name,
        "status": status,
        "created_at": created_at,
        "agents": agents if agents is not None else ["a", "b"],
        "pid": 1234,
        "query": query,
        "paths": ["/secret/path"],
    }
    if completed_at is not None:
        state["completed_at"] = completed_at
    (folder / "state.json").write_text(json.dumps(state), encoding="utf-8")
    if results is not None:
        (folder / "results.json").write_text(json.dumps(results), encoding="utf-8")
    return folder


def _set_run(monkeypatch, run_time: float | None) -> None:
    monkeypatch.setattr(plan_detail, "read_task_runs", lambda *args, **kwargs: [])
    events = [{"type": "plan_run", "t": run_time}] if run_time is not None else []
    monkeypatch.setattr(plan_detail, "read_plan_events", lambda *args, **kwargs: events)
    monkeypatch.setattr(
        plan_detail, "sibling_plans", lambda *args: {"intent_known": True, "siblings": []}
    )


def test_two_recons_inside_window_are_listed(tmp_path: Path, monkeypatch) -> None:
    _write_plan(tmp_path)
    first_run = INTENT_EPOCH + 500
    _set_run(monkeypatch, first_run)
    _write_recon(tmp_path, "rec-one", created_at=INTENT_EPOCH)
    _write_recon(tmp_path, "rec-two", created_at=first_run)

    detail = plan_detail.build_plan_detail(tmp_path, "example")

    assert [item["recon_id"] for item in detail["recons"]] == ["rec-one", "rec-two"]
    assert detail["run_window"] == {"start": first_run - 300, "end": first_run}


def test_recons_outside_window_are_excluded(tmp_path: Path, monkeypatch) -> None:
    _write_plan(tmp_path)
    first_run = INTENT_EPOCH + 500
    _set_run(monkeypatch, first_run)
    _write_recon(tmp_path, "before-intent", created_at=INTENT_EPOCH - 1)
    _write_recon(tmp_path, "inside", created_at=first_run)
    _write_recon(tmp_path, "after-first-run", created_at=first_run + 1)
    # A later run event must not widen the bound past the first run time.
    monkeypatch.setattr(plan_detail, "read_plan_events", lambda *args, **kwargs: [
        {"type": "plan_run", "t": first_run},
        {"type": "plan_run", "t": first_run + 1000},
    ])

    detail = plan_detail.build_plan_detail(tmp_path, "example")

    assert [item["recon_id"] for item in detail["recons"]] == ["inside"]


def test_plan_not_run_yet_includes_recons_since_intent(tmp_path: Path, monkeypatch) -> None:
    _write_plan(tmp_path)
    _set_run(monkeypatch, None)
    _write_recon(tmp_path, "before-intent", created_at=INTENT_EPOCH - 1)
    _write_recon(tmp_path, "after-intent", created_at=INTENT_EPOCH + 10)
    _write_recon(tmp_path, "much-later", created_at=INTENT_EPOCH + 100000)

    detail = plan_detail.build_plan_detail(tmp_path, "example")

    assert [item["recon_id"] for item in detail["recons"]] == ["after-intent", "much-later"]


def test_plan_without_recons_has_no_recons_key(tmp_path: Path, monkeypatch) -> None:
    _write_plan(tmp_path)
    _set_run(monkeypatch, INTENT_EPOCH + 500)

    detail = plan_detail.build_plan_detail(tmp_path, "example")

    assert "recons" not in detail


def test_unknown_or_missing_intent_has_no_recons_key(tmp_path: Path, monkeypatch) -> None:
    _write_recon(tmp_path, "rec-one", created_at=INTENT_EPOCH + 10)
    _set_run(monkeypatch, None)

    _write_plan(tmp_path, intent_ref="int_000000")
    detail = plan_detail.build_plan_detail(tmp_path, "example")
    assert "recons" not in detail
    assert detail["intent_text"] is None

    (tmp_path / ".snodo" / "plans" / "example" / "plan.yml").write_text(yaml.safe_dump({
        "name": "example",
        "intent": "Build it",
        "waves": [{"id": 1, "tasks": ["a"]}],
    }), encoding="utf-8")
    detail = plan_detail.build_plan_detail(tmp_path, "example")
    assert "recons" not in detail


def test_reader_failure_keeps_rest_of_detail(tmp_path: Path, monkeypatch) -> None:
    _write_plan(tmp_path)
    _set_run(monkeypatch, INTENT_EPOCH + 500)

    def explode(*args, **kwargs):
        raise RuntimeError("reader failed")

    monkeypatch.setattr(plan_detail, "plan_recons", explode)
    detail = plan_detail.build_plan_detail(tmp_path, "example")

    assert "recons" not in detail
    assert detail["name"] == "example"
    assert detail["intent_text"] == "Build it"
    assert detail["tasks"]["a"]["status"] == "pending"


def test_recon_state_change_changes_detail_digest(tmp_path: Path, monkeypatch) -> None:
    _write_plan(tmp_path)
    first_run = INTENT_EPOCH + 500
    _set_run(monkeypatch, first_run)
    folder = _write_recon(
        tmp_path, "rec-changing", created_at=INTENT_EPOCH + 10, status="running",
    )

    running_detail = plan_detail.build_plan_detail(tmp_path, "example")
    running_payload = build_plan_detail_payload(running_detail, "example", tmp_path)
    assert running_payload is not None

    (folder / "state.json").write_text(json.dumps({
        "recon_id": "rec-changing",
        "status": "complete",
        "created_at": INTENT_EPOCH + 10,
        "completed_at": INTENT_EPOCH + 100,
        "agents": ["a", "b"],
    }), encoding="utf-8")
    (folder / "results.json").write_text(json.dumps([
        {"agent": "a", "summary": "ok"},
        {"agent": "b", "summary": "ok"},
    ]), encoding="utf-8")

    complete_detail = plan_detail.build_plan_detail(tmp_path, "example")
    complete_payload = build_plan_detail_payload(complete_detail, "example", tmp_path)
    assert complete_payload is not None

    assert running_detail["recons"][0]["status"] == "running"
    assert complete_detail["recons"][0]["status"] == "complete"
    assert complete_detail["recons"][0]["succeeded_agents"] == 2
    assert plan_detail_digest(running_payload) != plan_detail_digest(complete_payload)


def test_recon_items_carry_no_query_or_secret_text(tmp_path: Path, monkeypatch) -> None:
    _write_plan(tmp_path)
    _set_run(monkeypatch, INTENT_EPOCH + 500)
    _write_recon(
        tmp_path,
        "rec-secret",
        created_at=INTENT_EPOCH + 10,
        completed_at=INTENT_EPOCH + 100,
        status="complete",
        agents=["hidden-agent-name"],
        results=[{"agent": "hidden-agent-name", "error": "UNIQUE-RESULT-MARKER"}],
        query="UNIQUE-QUERY-MARKER",
    )

    detail = plan_detail.build_plan_detail(tmp_path, "example")

    serialized = json.dumps(detail)
    assert "UNIQUE-QUERY-MARKER" not in serialized
    assert "UNIQUE-RESULT-MARKER" not in serialized
    assert "hidden-agent-name" not in serialized
    assert "/secret/path" not in serialized
    assert len(detail["recons"]) == 1
    assert set(detail["recons"][0]) == {
        "recon_id",
        "created_at",
        "completed_at",
        "status",
        "agent_count",
        "succeeded_agents",
        "failed_agents",
        "inferred",
    }
