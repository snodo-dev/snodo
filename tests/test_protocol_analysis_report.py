"""Tests for building and rendering the protocol analysis report."""

from __future__ import annotations

import json
from pathlib import Path

from snodo.protocol_analysis_report import (
    ASSOCIATION_NOTE,
    build_protocol_analysis_report,
    render_protocol_analysis,
    render_protocol_analysis_json,
    render_protocol_analysis_text,
)


BOUNDARY = "2026-01-10T00:00:00+00:00"
BACKUP = "protocol.yml.bak-20260110T000000Z"


def _event(timestamp, event_type, data):
    return {
        "sequence": 1,
        "timestamp": timestamp,
        "event_type": event_type,
        "project_id": "test",
        "data": data,
        "previous_hash": "",
        "event_hash": "",
    }


def _write_audit(root: Path, events: list[dict]) -> None:
    snodo = root / ".snodo"
    snodo.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(event) for event in events]
    (snodo / "audit.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_backup(root: Path) -> None:
    snodo = root / ".snodo"
    snodo.mkdir(parents=True, exist_ok=True)
    (snodo / BACKUP).write_text("protocol_id: test\n", encoding="utf-8")


def _write_state(root: Path, task_id: str, state: dict) -> None:
    task_dir = root / ".snodo" / "tasks" / task_id
    task_dir.mkdir(parents=True, exist_ok=True)
    (task_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")


def _state(completed_at, *, started_at=None, halt=None, usage=None):
    state = {
        "task_id": None,
        "started_at": started_at,
        "completed_at": completed_at,
        "status": "completed",
        "usage": usage or [],
    }
    if halt is not None:
        state["halt"] = halt
    return state


def _validate(timestamp, phase, invoked, results):
    return _event(
        timestamp,
        "validate",
        {
            "op": "validate",
            "phase": phase,
            "validators_invoked": invoked,
            "results": results,
        },
    )


def _verdict(validator_id, severity, reused=False):
    return {"validator_id": validator_id, "severity": severity, "reused": reused}


def _two_cohort_project(root: Path) -> None:
    _write_backup(root)
    events = [
        _validate(
            "2026-01-05T00:00:00Z",
            "pre",
            ["alpha"],
            [_verdict("alpha", "pass"), _verdict("alpha", "blocker")],
        ),
        _validate(
            "2026-01-11T00:00:00Z",
            "pre",
            ["beta"],
            [_verdict("beta", "warn"), _verdict("beta", "pass")],
        ),
        _event(
            "2026-01-05T12:00:00Z",
            "task_merged",
            {"op": "task_merged", "task_ref": "before", "merge_sha": "a" * 40},
        ),
        _event(
            "2026-01-05T12:01:00Z",
            "human_review_recorded",
            {
                "op": "human_review_recorded",
                "task_ref": "before",
                "merge_sha": "a" * 40,
                "verdict": "accepted",
            },
        ),
        _event(
            "2026-01-11T12:00:00Z",
            "task_merged",
            {"op": "task_merged", "task_ref": "after", "merge_sha": "b" * 40},
        ),
        _event(
            "2026-01-11T12:01:00Z",
            "human_review_recorded",
            {
                "op": "human_review_recorded",
                "task_ref": "after",
                "merge_sha": "b" * 40,
                "verdict": "amended",
            },
        ),
        _event(
            "2026-01-11T12:02:00Z",
            "human_review_recorded",
            {
                "op": "human_review_recorded",
                "task_ref": "missing-task",
                "merge_sha": "e" * 40,
                "verdict": "accepted",
            },
        ),
    ]
    _write_audit(root, events)
    _write_state(
        root,
        "before",
        _state(
            "2026-01-05T12:00:00Z",
            started_at="2026-01-05T11:00:00Z",
            halt={
                "halt_type": "blocker",
                "raw_halt_type": "blocked",
                "attempts": {
                    "total": 1,
                    "history": [{"attempt": 1, "outcome": "resolved"}],
                },
            },
            usage=[{
                "input_tokens": 100,
                "output_tokens": 50,
                "duration_ms": 1200,
                "cost": 0.5,
            }],
        ),
    )
    _write_state(
        root,
        "after",
        _state(
            "2026-01-11T12:00:00Z",
            started_at="2026-01-11T10:00:00Z",
            halt={
                "halt_type": "blocker",
                "raw_halt_type": "execution_error",
                "attempts": {
                    "total": 2,
                    "history": [
                        {"attempt": 1, "outcome": "resolved"},
                        {"attempt": 2, "outcome": "resolved"},
                    ],
                },
            },
            usage=[{
                "input_tokens": 40,
                "output_tokens": 20,
                "duration_ms": 300,
            }],
        ),
    )
    _write_state(
        root,
        "no-completion",
        _state(None, started_at="2026-01-09T00:00:00Z"),
    )
    _write_state(
        root,
        "spanning",
        _state("2026-01-11T00:00:00Z", started_at="2026-01-09T23:00:00Z"),
    )


def test_two_cohort_result_builds_with_measures_and_missing_note(tmp_path):
    _two_cohort_project(tmp_path)
    result = build_protocol_analysis_report(tmp_path)

    assert result["schema"].startswith("snodo.")
    assert result["schema"].endswith(".v1")
    assert result["cohort_count"] == 2
    assert len(result["cohorts"]) == 2
    assert result["windows"] == result["cohorts"]
    assert result["cohorts_are_time_based"] is True
    assert "time-based" in result["note"]
    assert "not protocol versions" in result["note"]
    assert "unmatched review" in result["note"]
    assert "no-completion" in result["note"]
    assert "spanning" in result["note"]
    assert result["missing"]["unassigned_ids"] == ["no-completion"]
    assert result["missing"]["spanning_ids"] == ["spanning"]
    assert result["missing"]["unmatched_review_ids"] == ["e" * 40]
    assert result["missing"]["usage_tasks_with_missing_values"] == 1

    before, after = result["cohorts"]
    assert before["start"] is None
    assert before["end"] == BOUNDARY
    assert after["start"] == BOUNDARY
    assert after["end"] is None
    assert before["task_count"] == 1
    assert after["task_count"] == 1
    assert before["validators"]["alpha"]["pre"]["blocker_count"] == 1
    assert after["validators"]["beta"]["pre"]["warn_count"] == 1
    assert before["halt_count"] == 1
    assert after["environment_fault_count"] == 1
    assert after["first_pass"]["rate"] == 1.0
    assert before["review_outcomes"]["accepted"] == 1
    assert before["review_outcomes"]["acceptance_rate"] == 1.0
    assert after["review_outcomes"]["amended"] == 1
    assert after["review_outcomes"]["acceptance_rate"] == 0.0
    assert before["usage"]["totals"]["cost"] == 0.5
    assert after["usage"]["totals"]["cost"] is None


def test_two_cohort_text_shows_sections_bounds_rates_and_closing_association(tmp_path):
    _two_cohort_project(tmp_path)
    result = build_protocol_analysis_report(tmp_path)
    text = render_protocol_analysis_text(result)

    assert "Cohort summary:" in text
    assert "Cohort 1" in text and "Cohort 2" in text
    assert text.count(BOUNDARY) == 4
    assert "100.0% (1/1)" in text
    assert "acceptance rate 100.0% (1/1)" in text
    assert "acceptance rate 0.0% (0/1)" in text
    assert "input_tokens" in text and "duration_ms" in text
    assert "Tasks with value" in text
    assert "unmatched review" in text
    assert ASSOCIATION_NOTE in text
    assert "\x1b[" not in text
    assert max(map(len, (line for line in text.splitlines() if BOUNDARY in line))) <= 120



def test_json_rendering_round_trips_to_the_same_data(tmp_path):
    _two_cohort_project(tmp_path)
    result = build_protocol_analysis_report(tmp_path)

    rendered = render_protocol_analysis_json(result)
    parsed = json.loads(rendered)

    assert parsed == result
    assert list(parsed) == sorted(parsed)
    assert parsed["schema"] == result["schema"]
    assert parsed["cohorts"][1]["usage"]["totals"]["cost"] is None
    assert render_protocol_analysis(result, as_json=True) == rendered


def test_no_backup_is_one_unbounded_cohort_and_empty_values_render_as_dash(tmp_path):
    result = build_protocol_analysis_report(tmp_path)
    text = render_protocol_analysis_text(result)

    assert result["cohort_count"] == 1
    assert len(result["cohorts"]) == 1
    cohort = result["cohorts"][0]
    assert cohort["start"] is None
    assert cohort["end"] is None
    assert cohort["task_count"] == 0
    assert cohort["first_pass"]["rate"] is None
    assert cohort["environment_fault_share"] is None
    assert cohort["review_outcomes"]["acceptance_rate"] is None
    assert cohort["usage"]["totals"]["input_tokens"] is None
    assert result["missing_note"] == "none"
    assert "Missing or unmatched: none." in result["note"]

    assert "Cohort 1" in text
    assert "Cohort 2" not in text
    assert "- (0/0)" in text
    assert "acceptance rate - (0/0)" in text
    assert "input_tokens" in text and "0/0" in text
    assert ASSOCIATION_NOTE in text

    parsed = json.loads(render_protocol_analysis_json(result))
    assert parsed == result
    assert parsed["cohorts"][0]["first_pass"]["rate"] is None


def test_builder_and_renderers_print_nothing_and_write_nothing(tmp_path, capsys):
    _two_cohort_project(tmp_path)
    before = {
        path.relative_to(tmp_path): path.read_bytes()
        for path in tmp_path.rglob("*")
        if path.is_file()
    }

    result = build_protocol_analysis_report(tmp_path)
    render_protocol_analysis_text(result)
    render_protocol_analysis_json(result)

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    after = {
        path.relative_to(tmp_path): path.read_bytes()
        for path in tmp_path.rglob("*")
        if path.is_file()
    }
    assert after == before


def test_compact_text_note_preserves_full_json(monkeypatch, tmp_path):
    unassigned = [f"task-{i}" for i in range(7)]
    spanning = [f"span-{i}" for i in range(6)]
    unmatched = ["agent-a", "agent-b", "agent-a", "agent-a", "agent-c", "agent-d", "agent-e", "agent-f"]
    cohort = {
        "task_count": 1366,
        "recoveries": 280,
        "recoveries_per_task": 280 / 1366,
        "escalations": 8,
        "escalations_per_task": 8 / 1366,
    }
    monkeypatch.setattr(
        "snodo.protocol_analysis_report.analyze_protocol_cohorts",
        lambda root: {"cohorts": [cohort], "unassigned_ids": unassigned,
                      "unassigned_count": len(unassigned), "spanning_ids": spanning,
                      "spanning_count": len(spanning)},
    )
    monkeypatch.setattr(
        "snodo.protocol_analysis_report.review_and_usage_by_cohort",
        lambda root, cohorts: {"unmatched_review_ids": unmatched,
                               "unmatched_review_count": len(unmatched)},
    )
    result = build_protocol_analysis_report(tmp_path)
    text = render_protocol_analysis_text(result)
    assert "7 unassigned task(s): task-0, task-1, task-2, task-3, task-4, and 2 more" in text
    assert "6 spanning task(s): span-0, span-1, span-2, span-3, span-4, and 1 more" in text
    assert ("8 unmatched review(s): agent-a (3), agent-b (1), agent-c (1), "
            "agent-d (1), agent-e (1), and 1 more") in text
    assert "0.205" in text
    assert "0.0059" in text
    parsed = json.loads(render_protocol_analysis_json(result))
    assert parsed == result
    assert parsed["missing"]["unassigned_ids"] == unassigned
    assert parsed["missing"]["spanning_ids"] == spanning
    assert parsed["missing"]["unmatched_review_ids"] == unmatched
    assert parsed["cohorts"][0]["recoveries_per_task"] == 280 / 1366
    assert "task-6" in parsed["note"]


def test_validator_sorting_and_folding():
    def stats(passed, warned, blocked, reused=0):
        fresh = passed + warned + blocked
        return {"counts": {"pass": passed, "warn": warned, "blocker": blocked},
                "denominator": fresh, "reused_count": reused, "total_count": fresh + reused}

    cohort = {"validators": {
        "low": {"pre": stats(2, 0, 0, 1)},
        "tiny": {"post": stats(0, 1, 1)},
        "less": {"pre": stats(8, 0, 2)},
        "more": {"pre": stats(2, 0, 3)},
        "tie": {"pre": stats(4, 0, 6)},
    }}
    text = render_protocol_analysis_text({"cohorts": [cohort]})
    assert text.index("tie ") < text.index("more ") < text.index("less ") < text.index("Other (2 validators)")
    folded = next(line for line in text.splitlines() if "Other (2 validators)" in line)
    assert "5" in folded and "2 (50.0%)" in folded
    assert folded.count("1 (25.0%)") == 2
    assert folded.rstrip().endswith("1")
    assert render_protocol_analysis_json({"cohorts": [cohort]}) == json.dumps(
        {"schema": "snodo.protocol_analysis.v1", "cohorts": [cohort]}, indent=2, sort_keys=True
    ) + "\n"
