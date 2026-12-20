"""Tests for the read-only ``snodo protocol analyze`` command."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml
from typer.main import get_command
from typer.testing import CliRunner

from snodo.cli.commands.protocol_cmd import app
from snodo.protocol_analysis_report import ASSOCIATION_NOTE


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


def _state(completed_at, *, started_at=None):
    return {
        "task_id": None,
        "started_at": started_at,
        "completed_at": completed_at,
        "status": "completed",
        "usage": [],
    }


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


def _verdict(validator_id, severity):
    return {"validator_id": validator_id, "severity": severity, "reused": False}


def _write_protocol(root: Path) -> None:
    snodo = root / ".snodo"
    snodo.mkdir(parents=True, exist_ok=True)
    (snodo / "protocol.yml").write_text(
        yaml.safe_dump({"protocol_id": "test", "name": "Test"}), encoding="utf-8"
    )


def _two_cohort_project(root: Path) -> None:
    _write_protocol(root)
    _write_backup(root)
    _write_audit(
        root,
        [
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
        ],
    )
    _write_state(
        root,
        "before",
        _state("2026-01-05T12:00:00Z", started_at="2026-01-05T11:00:00Z"),
    )
    _write_state(
        root,
        "after",
        _state("2026-01-11T12:00:00Z", started_at="2026-01-11T10:00:00Z"),
    )


def _snapshot(root: Path) -> dict[Path, tuple[bytes, str]]:
    return {
        path.relative_to(root): (
            path.read_bytes(),
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _invoke(monkeypatch, root: Path | None, *args):
    monkeypatch.setattr(
        "snodo.infrastructure.paths.resolve_project_root",
        lambda: None if root is None else str(root),
    )
    return CliRunner().invoke(app, ["analyze", *args])


def test_analyze_is_registered_read_only_subcommand():
    commands = get_command(app).commands
    assert {"schema", "validate", "diff", "apply", "analyze"} <= set(commands)
    options = [
        option for param in commands["analyze"].params for option in param.opts
    ]
    assert "--json" in options
    assert not any(
        option in {"--yes", "-y", "--force"} or option.startswith("--yes=")
        for option in options
    )


def test_text_output_shows_both_cohorts_and_closing_note(tmp_path, monkeypatch):
    _two_cohort_project(tmp_path)
    result = _invoke(monkeypatch, tmp_path)
    assert result.exit_code == 0, result.output
    text = result.stdout
    assert "Protocol analysis report" in text
    assert "Cohort 1" in text
    assert "Cohort 2" in text
    assert f"Bounds: start -, end {BOUNDARY}" in text
    assert f"Bounds: start {BOUNDARY}, end -" in text
    assert "Tasks: 1" in text
    assert "blocker 50.0% (1/2)" in text
    assert "acceptance rate 100.0% (1/1)" in text
    assert "acceptance rate 0.0% (0/1)" in text
    assert ASSOCIATION_NOTE in text
    assert "No completed tasks yet." not in text


def test_json_output_parses_as_the_report_document(tmp_path, monkeypatch):
    _two_cohort_project(tmp_path)
    result = _invoke(monkeypatch, tmp_path, "--json")
    assert result.exit_code == 0, result.output
    parsed = json.loads(result.stdout)
    assert parsed["schema"].startswith("snodo.")
    assert parsed["schema"].endswith(".v1")
    assert parsed["ok"] is True
    assert parsed["cohort_count"] == 2
    assert len(parsed["cohorts"]) == 2
    assert parsed["cohorts"][0]["task_count"] == 1
    assert parsed["cohorts"][0]["validators"]["alpha"]["pre"]["blocker_count"] == 1
    assert parsed["cohorts"][1]["review_outcomes"]["amended"] == 1
    assert "No completed tasks" not in result.stdout


def test_empty_project_with_no_backups_is_one_cohort_with_a_note(
    tmp_path, monkeypatch
):
    result = _invoke(monkeypatch, tmp_path)
    assert result.exit_code == 0, result.output
    text = result.stdout
    assert "Cohort 1" in text
    assert "Cohort 2" not in text
    assert "Bounds: start -, end -" in text
    assert "Tasks: 0" in text
    assert "No completed tasks yet." in text
    assert ASSOCIATION_NOTE in text


def test_empty_project_json_is_parseable_and_has_one_cohort(tmp_path, monkeypatch):
    result = _invoke(monkeypatch, tmp_path, "--json")
    assert result.exit_code == 0, result.output
    parsed = json.loads(result.stdout)
    assert parsed["cohort_count"] == 1
    assert parsed["cohorts"][0]["task_count"] == 0
    assert parsed["cohorts"][0]["start"] is None
    assert parsed["cohorts"][0]["end"] is None


def test_analyze_writes_nothing_and_never_prompts(tmp_path, monkeypatch):
    _two_cohort_project(tmp_path)
    # Include records outside the analysis readers to prove they stay untouched.
    (tmp_path / ".snodo" / "state.json").write_text(
        json.dumps({"current_mode": "decide"}), encoding="utf-8"
    )
    session_dir = tmp_path / ".snodo" / "sessions"
    session_dir.mkdir(parents=True)
    (session_dir / "session.json").write_text(
        json.dumps({"session_id": "s1", "status": "active"}), encoding="utf-8"
    )
    before = _snapshot(tmp_path)

    def fail_input(*_args, **_kwargs):
        raise AssertionError("analyze must not prompt")

    monkeypatch.setattr("builtins.input", fail_input)
    for args in ((), ("--json",)):
        result = _invoke(monkeypatch, tmp_path, *args)
        assert result.exit_code == 0, result.output

    assert _snapshot(tmp_path) == before


def test_not_inside_a_project_reports_error_without_writing(
    tmp_path, monkeypatch, capsys
):
    from snodo.cli.commands.protocol_cmd import protocol_analyze_command

    monkeypatch.setattr(
        "snodo.infrastructure.paths.resolve_project_root", lambda: None
    )
    assert protocol_analyze_command() == 1
    assert "Not inside a snodo project." in capsys.readouterr().err

    assert protocol_analyze_command(json_output=True) == 1
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["ok"] is False
    assert parsed["schema"] == "snodo.protocol_analyze.v1"
