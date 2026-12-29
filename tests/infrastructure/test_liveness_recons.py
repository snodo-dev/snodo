"""Tests for running recon records in the local liveness snapshot."""

from __future__ import annotations

import json
from pathlib import Path

from snodo.infrastructure.liveness_recons import collect_recons
from snodo.infrastructure.recon_progress import read_recon_progress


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


def _write_recon(recon_dir: Path, query: str) -> None:
    recon_dir.mkdir(parents=True)
    (recon_dir / "state.json").write_text(json.dumps({
        "recon_id": "rec_live",
        "query": query,
        "paths": ["SECRET_SOURCE_PATH"],
        "agents": [["model-a"], ["model-b"]],
        "status": "running",
        "created_at": 1.0,
    }), encoding="utf-8")
    events = [
        _event(0, "model-a", "start", timestamp="2026-12-29T00:00:01+00:00"),
        _event(0, "model-a", "tool_turn", {"tools": [{
            "name": "read_file",
            "arguments": {"path": "SECRET_ARGUMENT_PATH"},
        }]}, timestamp="2026-12-29T00:00:02+00:00"),
        _event(0, "model-a", "finish", {"answer": "SECRET_ANSWER_TEXT"},
               timestamp="2026-12-29T00:00:03+00:00"),
        _event(1, "model-b", "failure", {"error": "SECRET_ERROR_TEXT"},
               timestamp="2026-12-29T00:00:04+00:00"),
    ]
    (recon_dir / "events.jsonl").write_text(
        "\n".join(events) + "\n", encoding="utf-8",
    )


def test_collect_recons_carries_agents_as_the_reader_returns_them(tmp_path: Path):
    recon_dir = tmp_path / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    now = (recon_dir / "state.json").stat().st_mtime + 1

    recons = collect_recons(tmp_path / "recons", now)

    assert len(recons) == 1
    recon = recons[0]
    assert recon["agents"] == read_recon_progress(recon_dir)
    assert recon["agent_count"] == 2
    assert recon["agents"][0] == {
        "lane": 0,
        "model": "model-a",
        "turns": 1,
        "last_event": "finish",
        "last_tool": "read_file",
        "last_activity_at": "2026-12-29T00:00:03+00:00",
    }
    assert recon["agents"][1]["last_event"] == "failure"


def test_recon_agents_never_carry_arguments_paths_answers_or_errors(tmp_path: Path):
    recon_dir = tmp_path / "recons" / "rec_live"
    _write_recon(recon_dir, "question")
    now = (recon_dir / "state.json").stat().st_mtime + 1

    recons = collect_recons(tmp_path / "recons", now)
    serialized = json.dumps(recons)

    for secret in (
        "SECRET_SOURCE_PATH",
        "SECRET_ARGUMENT_PATH",
        "SECRET_ERROR_TEXT",
        "SECRET_ANSWER_TEXT",
    ):
        assert secret not in serialized


def test_question_excerpt_stays_at_200_characters(tmp_path: Path):
    recon_dir = tmp_path / "recons" / "rec_live"
    _write_recon(recon_dir, "q" * 250)
    now = (recon_dir / "state.json").stat().st_mtime + 1

    recons = collect_recons(tmp_path / "recons", now)

    assert len(recons[0]["query"]) == 200
