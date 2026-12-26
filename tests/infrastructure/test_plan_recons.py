"""The plan recon reader lists recons in the inclusive planning window."""

from __future__ import annotations

import json
from pathlib import Path

from snodo.infrastructure.plan_recons import plan_recons


def _write_recon(
    project: Path,
    name: str,
    *,
    created_at,
    status: str = "complete",
    completed_at=None,
    agents: list | None = None,
    results: object = None,
    recon_id: str | None = None,
    query: str = "SECRET QUERY TEXT",
) -> Path:
    folder = project / ".snodo" / "recons" / name
    folder.mkdir(parents=True)
    state = {
        "recon_id": recon_id or name,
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


def test_window_excludes_outside_and_includes_bounds(tmp_path: Path) -> None:
    intent = "2026-01-01T00:10:00+00:00"
    intent_epoch = 1767226200.0
    until = 1767226500.0
    _write_recon(tmp_path, "before", created_at=intent_epoch - 1)
    _write_recon(tmp_path, "at-start", created_at=intent_epoch)
    _write_recon(tmp_path, "inside", created_at=intent_epoch + 100)
    _write_recon(tmp_path, "at-end", created_at=until)
    _write_recon(tmp_path, "after", created_at=until + 1)

    rows = plan_recons(tmp_path, intent, until)

    assert [row["recon_id"] for row in rows] == ["at-start", "inside", "at-end"]


def test_running_recon_without_completion_or_results(tmp_path: Path) -> None:
    intent = "2026-01-01T00:00:00+00:00"
    _write_recon(
        tmp_path,
        "rec-running",
        created_at=1767225600.0,
        status="running",
        agents=["a", "b", "c"],
        query="do not leak this",
    )

    rows = plan_recons(tmp_path, intent, None)

    assert len(rows) == 1
    row = rows[0]
    assert row["status"] == "running"
    assert row["completed_at"] is None
    assert row["agent_count"] == 3
    assert row["succeeded_agents"] == 0
    assert row["failed_agents"] == 0
    assert row["inferred"] is True
    assert set(row) == {
        "recon_id",
        "created_at",
        "completed_at",
        "status",
        "agent_count",
        "succeeded_agents",
        "failed_agents",
        "inferred",
    }


def test_finished_recon_counts_results(tmp_path: Path) -> None:
    intent = "2026-01-01T00:00:00+00:00"
    _write_recon(
        tmp_path,
        "rec-finished",
        created_at=1767225600.0,
        completed_at=1767225900.0,
        status="complete",
        agents=["a", "b", "c"],
        results=[
            {"agent": "a", "summary": "ok"},
            {"agent": "b", "error": "boom", "summary": "failed"},
            {"agent": "c", "error": "", "summary": "ok"},
        ],
    )

    rows = plan_recons(tmp_path, intent, None)

    assert len(rows) == 1
    assert rows[0]["agent_count"] == 3
    assert rows[0]["succeeded_agents"] == 2
    assert rows[0]["failed_agents"] == 1
    assert rows[0]["completed_at"] == 1767225900.0


def test_newest_twenty_returned_oldest_first(tmp_path: Path) -> None:
    intent = "2026-01-01T00:00:00+00:00"
    start = 1767225600.0
    for index in range(30):
        _write_recon(tmp_path, f"rec-{index:02d}", created_at=start + index)

    rows = plan_recons(tmp_path, intent, None)

    assert len(rows) == 20
    assert [row["created_at"] for row in rows] == [start + index for index in range(10, 30)]
    assert [row["recon_id"] for row in rows] == [f"rec-{index:02d}" for index in range(10, 30)]


def test_malformed_recon_folder_is_skipped(tmp_path: Path) -> None:
    intent = "2026-01-01T00:00:00+00:00"
    bad = tmp_path / ".snodo" / "recons" / "broken"
    bad.mkdir(parents=True)
    (bad / "state.json").write_text("{not valid json", encoding="utf-8")
    _write_recon(tmp_path, "good", created_at=1767225601.0)

    rows = plan_recons(tmp_path, intent, None)

    assert [row["recon_id"] for row in rows] == ["good"]


def test_missing_folder_and_bad_intent_times_return_empty(tmp_path: Path) -> None:
    assert plan_recons(tmp_path, "2026-01-01T00:00:00+00:00", None) == []

    _write_recon(tmp_path, "rec-1", created_at=1767225600.0)
    assert plan_recons(tmp_path, None, None) == []
    assert plan_recons(tmp_path, "", None) == []
    assert plan_recons(tmp_path, "not a timestamp", None) == []


def test_output_never_contains_query_or_hidden_fields(tmp_path: Path) -> None:
    intent = "2026-01-01T00:00:00+00:00"
    _write_recon(
        tmp_path,
        "rec-secret",
        created_at=1767225600.0,
        completed_at=1767225700.0,
        status="complete",
        agents=["hidden-agent-name"],
        results=[{"agent": "hidden-agent-name", "error": "secret result text"}],
        query="UNIQUE-QUERY-MARKER",
    )

    rows = plan_recons(tmp_path, intent, None)

    assert len(rows) == 1
    serialized = json.dumps(rows)
    assert "UNIQUE-QUERY-MARKER" not in serialized
    assert "/secret/path" not in serialized
    assert "hidden-agent-name" not in serialized
    assert "secret result text" not in serialized
    assert "query" not in rows[0]
    assert "paths" not in rows[0]
    assert "agents" not in rows[0]
