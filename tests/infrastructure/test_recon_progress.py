"""Read per-agent recon progress from the recon's own files."""

from __future__ import annotations

import json
from pathlib import Path

from snodo.infrastructure.recon_progress import read_recon_progress


def _write_state(recon_dir: Path, agents: list) -> None:
    recon_dir.mkdir(parents=True, exist_ok=True)
    state = {
        "recon_id": "rec-test",
        "query": "find the secrets",
        "paths": ["/secret/source/path"],
        "agents": agents,
        "status": "running",
        "created_at": 1.0,
    }
    (recon_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")


def _event(lane: int, model: str, kind: str, detail: dict | None = None,
           timestamp: str = "2026-12-29T00:00:00+00:00") -> str:
    return json.dumps({
        "timestamp": timestamp,
        "lane": lane,
        "agent": "agent",
        "model": model,
        "kind": kind,
        "detail": detail or {},
    })


def _write_events(recon_dir: Path, lines: list[str]) -> None:
    (recon_dir / "events.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_two_agents_are_at_different_points(tmp_path: Path) -> None:
    recon_dir = tmp_path / "rec"
    _write_state(recon_dir, [["model-a"], ["model-b"]])
    _write_events(recon_dir, [
        _event(0, "model-a", "start", timestamp="2026-12-29T00:00:01+00:00"),
        _event(0, "model-a", "tool_turn", {"tools": [
            {"name": "read_file", "arguments": {"path": "/secret/a.py"}},
        ]}, timestamp="2026-12-29T00:00:02+00:00"),
        _event(0, "model-a", "tool_turn", {"tools": [
            {"name": "grep", "arguments": {"pattern": "secret"}},
            {"name": "read_file", "arguments": {"path": "/secret/b.py"}},
        ]}, timestamp="2026-12-29T00:00:03+00:00"),
        _event(1, "model-b", "start", timestamp="2026-12-29T00:00:04+00:00"),
    ])

    rows = read_recon_progress(recon_dir)

    assert rows == [
        {
            "lane": 0, "model": "model-a", "turns": 2,
            "last_event": "tool_turn", "last_tool": "read_file",
            "last_activity_at": "2026-12-29T00:00:03+00:00",
        },
        {
            "lane": 1, "model": "model-b", "turns": 0,
            "last_event": "start", "last_tool": None,
            "last_activity_at": "2026-12-29T00:00:04+00:00",
        },
    ]


def test_agent_that_has_not_started_is_still_listed(tmp_path: Path) -> None:
    recon_dir = tmp_path / "rec"
    _write_state(recon_dir, [["first-model", "second-model"], ["other-model"]])
    _write_events(recon_dir, [
        _event(0, "first-model", "start", timestamp="2026-12-29T00:00:01+00:00"),
    ])

    rows = read_recon_progress(recon_dir)

    assert len(rows) == 2
    assert rows[1] == {
        "lane": 1, "model": "other-model", "turns": 0,
        "last_event": None, "last_tool": None, "last_activity_at": None,
    }


def test_failover_changes_the_agent_model(tmp_path: Path) -> None:
    recon_dir = tmp_path / "rec"
    _write_state(recon_dir, [["first-model", "second-model"]])
    _write_events(recon_dir, [
        _event(0, "first-model", "start", timestamp="2026-12-29T00:00:01+00:00"),
        _event(0, "second-model", "failover", {"model": "second-model"},
               timestamp="2026-12-29T00:00:02+00:00"),
    ])

    rows = read_recon_progress(recon_dir)

    assert rows[0]["model"] == "second-model"
    assert rows[0]["last_event"] == "failover"
    assert rows[0]["last_activity_at"] == "2026-12-29T00:00:02+00:00"


def test_finished_and_failed_agents_report_their_kinds(tmp_path: Path) -> None:
    recon_dir = tmp_path / "rec"
    _write_state(recon_dir, [["model-a"], ["model-b"]])
    _write_events(recon_dir, [
        _event(0, "model-a", "tool_turn", {"tools": [{"name": "read_file", "arguments": {}}]},
               timestamp="2026-12-29T00:00:01+00:00"),
        _event(0, "model-a", "finish", {"answer": "the finished answer"},
               timestamp="2026-12-29T00:00:02+00:00"),
        _event(1, "model-b", "failure", {"error": "provider connection failed at /secret"},
               timestamp="2026-12-29T00:00:03+00:00"),
    ])

    rows = read_recon_progress(recon_dir)

    assert [(row["lane"], row["last_event"]) for row in rows] == [
        (0, "finish"), (1, "failure"),
    ]
    assert rows[0]["last_tool"] == "read_file"


def test_half_written_tail_and_unreadable_line_are_skipped(tmp_path: Path) -> None:
    recon_dir = tmp_path / "rec"
    _write_state(recon_dir, [["model-a"]])
    lines = [
        _event(0, "model-a", "start", timestamp="2026-12-29T00:00:01+00:00"),
        "{not valid json",
        _event(0, "model-a", "tool_turn", {"tools": [{"name": "grep", "arguments": {}}]},
               timestamp="2026-12-29T00:00:02+00:00"),
    ]
    content = "\n".join(lines) + '\n{"timestamp":"2026-12-29T00:00:03'
    (recon_dir / "events.jsonl").write_text(content, encoding="utf-8")
    with (recon_dir / "events.jsonl").open("ab") as stream:
        stream.write(b"\xff\xfe")

    rows = read_recon_progress(recon_dir)

    assert rows[0]["last_event"] == "tool_turn"
    assert rows[0]["turns"] == 1
    assert rows[0]["last_activity_at"] == "2026-12-29T00:00:02+00:00"


def test_missing_log_still_lists_agents_from_state(tmp_path: Path) -> None:
    recon_dir = tmp_path / "rec"
    _write_state(recon_dir, [["model-a"], ["model-b"]])

    rows = read_recon_progress(recon_dir)

    assert [(row["lane"], row["model"]) for row in rows] == [(0, "model-a"), (1, "model-b")]
    assert all(row["turns"] == 0 and row["last_event"] is None for row in rows)


def test_arguments_paths_answers_and_errors_never_reach_the_result(tmp_path: Path) -> None:
    recon_dir = tmp_path / "rec"
    _write_state(recon_dir, [["model-a"]])
    _write_events(recon_dir, [
        _event(0, "model-a", "tool_turn", {"tools": [
            {"name": "read_file", "arguments": {"path": "SECRET_ARGUMENT_PATH"}},
        ]}),
        _event(0, "model-a", "failure", {"error": "SECRET_ERROR_TEXT"}),
        _event(0, "model-a", "finish", {"answer": "SECRET_ANSWER_TEXT"}),
    ])

    rows = read_recon_progress(recon_dir)

    serialized = json.dumps(rows)
    for secret in (
        "SECRET_ARGUMENT_PATH", "/secret/source/path", "find the secrets",
        "SECRET_ERROR_TEXT", "SECRET_ANSWER_TEXT",
    ):
        assert secret not in serialized


def test_links_out_of_the_recon_folder_are_not_followed(tmp_path: Path) -> None:
    recon_dir = tmp_path / "rec"
    _write_state(recon_dir, [["model-a"]])
    outside = tmp_path / "outside.jsonl"
    outside.write_text(_event(0, "outside-model", "start") + "\n", encoding="utf-8")
    (recon_dir / "events.jsonl").symlink_to(outside)

    rows = read_recon_progress(recon_dir)

    assert rows == [{
        "lane": 0, "model": "model-a", "turns": 0,
        "last_event": None, "last_tool": None, "last_activity_at": None,
    }]

    outside_state = tmp_path / "outside-state.json"
    outside_state.write_text(json.dumps({"agents": [["hidden-model"]]}), encoding="utf-8")
    (recon_dir / "state.json").unlink()
    (recon_dir / "state.json").symlink_to(outside_state)
    (recon_dir / "events.jsonl").unlink()

    assert read_recon_progress(recon_dir) == []
