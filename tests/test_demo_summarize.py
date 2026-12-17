"""Tests for the demo run summary."""

import json

from demo.summarize import main, summarize


def _write_record(root, run, record):
    folder = root / run
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{run.split('-')[0]}.json").write_text(
        json.dumps(record), encoding="utf-8"
    )


def _record(**changes):
    record = {
        "schema": "snodo.demo-run-record.v1",
        "arm": "governed",
        "model": "m5/qwen4",
        "task_id": "task-1",
        "outcome": "passed",
        "halt_type": None,
        "wall_seconds": 12.5,
        "input_tokens": 100,
        "output_tokens": 50,
        "cost_usd": 0.01,
        "cost_source": "provider",
        "validator_findings": [],
        "verification": {"status": "passed", "reason": "ok"},
    }
    return record | changes


def test_summary_has_table_row_and_arm_counts(tmp_path):
    _write_record(tmp_path, "governed-1", _record())
    _write_record(
        tmp_path,
        "bare-1",
        _record(
            arm="bare",
            outcome="error",
            halt_type="environment_error",
            cost_usd=None,
            verification={"status": "skipped", "reason": "missing file"},
        ),
    )
    text = summarize(tmp_path)
    assert "| Run | Arm | Outcome | Halt type | Wall seconds |" in text
    assert (
        "| governed-1 | governed | passed | - | 12.5 | 100 | 50 | 0.01 | passed |"
        in text
    )
    assert (
        "| bare-1 | bare | error | environment_error | 12.5 | 100 | 50 | - | skipped |"
        in text
    )
    assert "- bare: error: 1" in text
    assert "- governed: passed: 1" in text
    assert "Records read: 2." in text
    assert "Some records have no cost value" in text
    assert "timings of different runs may come from different machines" in text


def test_missing_values_show_as_dash(tmp_path):
    _write_record(
        tmp_path,
        "governed-1",
        _record(
            halt_type=None,
            wall_seconds=None,
            input_tokens=None,
            output_tokens=None,
            cost_usd=None,
            verification={"status": None},
        ),
    )
    text = summarize(tmp_path)
    assert "| governed-1 | governed | passed | - | - | - | - | - | - |" in text


def test_missing_run_folder_is_listed(tmp_path):
    _write_record(tmp_path, "governed-1", _record())
    text = summarize(tmp_path)
    assert "Records read: 1." in text
    for name in ("bare-1", "bare-2", "bare-3", "governed-2", "governed-3"):
        assert name in text
    assert "Missing run folders:" in text


def test_running_twice_is_identical(tmp_path):
    _write_record(tmp_path, "governed-1", _record())
    assert main(["--results", str(tmp_path)]) == 0
    first = (tmp_path / "summary.md").read_bytes()
    assert main(["--results", str(tmp_path)]) == 0
    second = (tmp_path / "summary.md").read_bytes()
    assert first == second


def test_markdown_special_characters_are_escaped(tmp_path):
    _write_record(
        tmp_path,
        "governed-1",
        _record(outcome="a|b\n# heading", verification={"status": "passed"}),
    )
    text = summarize(tmp_path)
    assert "| governed-1 | governed | a\\|b # heading |" in text
    assert "\n# heading" not in text
