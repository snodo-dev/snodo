"""Read-only tests for the plan-graph validator facts module."""

import json
import os
from pathlib import Path

import yaml

from snodo.infrastructure.plan_graph_validators import MAX_LOG_BYTES, validators_for_task

PLAN = "plan"
TASK = "1.1_ticket"


def write_protocol(root: Path, validators) -> None:
    directory = root / ".snodo"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "protocol.yml").write_text(
        yaml.safe_dump({"validators": validators}), encoding="utf-8"
    )


def write_job(root: Path, name: str, meta: dict, *, usage=None, log=None, timestamp=1) -> Path:
    directory = root / ".snodo" / "jobs" / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "task.json").write_text(json.dumps(meta), encoding="utf-8")
    if usage is not None:
        (directory / "state.json").write_text(json.dumps({"usage": usage}), encoding="utf-8")
    if log is not None:
        path = directory / "stdout.log"
        path.write_text(log, encoding="utf-8")
        os.utime(path, (timestamp, timestamp))
    os.utime(directory, (timestamp, timestamp))
    return directory


def ticket_job(root: Path, name: str, *, usage=None, log=None, timestamp=1,
               plan: str = PLAN, task: str = TASK) -> Path:
    return write_job(
        root, name, {"task_id": task, "task_plan": plan},
        usage=usage, log=log, timestamp=timestamp,
    )


def run_job(root: Path, name: str, log: str, timestamp: int = 1) -> Path:
    return write_job(root, name, {"queue_run": True}, log=log, timestamp=timestamp)


def entry(role: str, model: str, timestamp, served_model=None) -> dict:
    return {
        "role": role, "model": model,
        "served_model": served_model, "timestamp": timestamp,
    }


def selected_line(validator: str, model: str, decided_by: str = "jev", p: float | None = None,
                  sampled: bool = False) -> str:
    suffix = ", sampled=true" if sampled else ""
    suffix += f", p={p}" if p is not None else ""
    return f"    {validator}: model selected {model} (decided_by={decided_by}{suffix})"


def test_model_from_usage_entries_prefers_served_and_newest(tmp_path):
    ticket_job(tmp_path, "old", timestamp=1, usage=[
        entry("validator:adr", "old-model", "2026-01-01", "old-served"),
    ])
    ticket_job(tmp_path, "new", timestamp=2, usage=[
        entry("validator:adr", "requested-old", "2026-01-01", "served-old"),
        entry("validator:adr", "requested-new", "2026-01-02", "served-new"),
        entry("validator:review", "requested-fallback", "2026-01-03", ""),
        entry("coder", "ignored", "2026-01-04"),
    ])
    job_id, validators = validators_for_task(tmp_path, PLAN, TASK)
    assert job_id == "new"
    by_id = {item["id"]: item for item in validators}
    assert by_id["adr"]["model"] == "served-new"
    assert by_id["review"]["model"] == "requested-fallback"
    assert "coder" not in by_id
    assert by_id["adr"]["decided_by"] is None
    assert by_id["adr"]["probability"] is None
    assert by_id["adr"]["outcome"] is None


def test_category_comes_from_protocol_and_unknown_is_null(tmp_path):
    write_protocol(tmp_path, [
        {"validator_id": "adr", "validator_type": "architecture"},
        {"validator_id": "security", "validator_type": "security"},
    ])
    ticket_job(tmp_path, "one", usage=[
        entry("validator:adr", "model-a", 1),
        entry("validator:mystery", "model-b", 2),
    ])
    _, validators = validators_for_task(tmp_path, PLAN, TASK)
    by_id = {item["id"]: item for item in validators}
    assert by_id["adr"]["category"] == "architecture"
    assert by_id["mystery"]["category"] is None


def test_selection_read_from_ticket_job_log(tmp_path):
    log = "\n".join([
        selected_line("security", "ocgo/deepseek-v4.1-flash", p=0.22, sampled=True),
        selected_line("quality", "qwen4", decided_by="default"),
        "    broken: model selected bad (decided_by=jev, p=invalid)",
        "    security: started (model ignored)",
    ])
    ticket_job(tmp_path, "one", usage=[
        entry("validator:security", "recorded-model", 1),
    ], log=log)
    _, validators = validators_for_task(tmp_path, PLAN, TASK)
    by_id = {item["id"]: item for item in validators}
    assert set(by_id) == {"security", "quality"}
    assert by_id["security"] == {
        "id": "security", "category": None, "model": "recorded-model",
        "decided_by": "jev", "probability": 0.22, "outcome": None,
    }
    assert by_id["quality"]["model"] == "qwen4"
    assert by_id["quality"]["decided_by"] == "default"
    assert by_id["quality"]["probability"] is None


def test_inline_queue_log_segment_stops_at_next_ticket_marker_and_wave_line(tmp_path):
    log = "\n".join([
        "Plan: plan",
        "Wave 1:",
        "  [1.1_ticket] executing...",
        selected_line("security", "inline-model", p=0.75),
        "  [1.2_other] completed in 1s",
        selected_line("adr", "leaked-after-marker"),
        "  [1.3_third] executing...",
        selected_line("review", "at-wave"),
        "Wave 2:",
        selected_line("quality", "leaked-after-wave"),
    ])
    run_job(tmp_path, "queue", log)
    job_id, validators = validators_for_task(tmp_path, PLAN, "1.1_ticket")
    assert job_id is None
    assert validators == [{
        "id": "security", "category": None, "model": "inline-model",
        "decided_by": "jev", "probability": 0.75, "outcome": None,
    }]
    _, third = validators_for_task(tmp_path, PLAN, "1.3_third")
    assert third == [{
        "id": "review", "category": None, "model": "at-wave",
        "decided_by": "jev", "probability": None, "outcome": None,
    }]


def test_newest_attempt_wins_when_ticket_appears_twice(tmp_path):
    log = "\n".join([
        "Plan: plan",
        "  [1.1_ticket] executing...",
        selected_line("security", "old-model", p=0.4),
        "unmerged branch found; attempting fast-path merge",
        "  [1.1_ticket] executing...",
        selected_line("adr", "new-model", decided_by="default"),
    ])
    run_job(tmp_path, "queue", log)
    _, validators = validators_for_task(tmp_path, PLAN, TASK)
    assert validators == [{
        "id": "adr", "category": None, "model": "new-model",
        "decided_by": "default", "probability": None, "outcome": None,
    }]


def test_newest_ticket_job_log_wins_over_older_job(tmp_path):
    ticket_job(tmp_path, "old", timestamp=1, log=selected_line("security", "old"))
    ticket_job(tmp_path, "new", timestamp=2, log=selected_line("security", "new"))
    job_id, validators = validators_for_task(tmp_path, PLAN, TASK)
    assert job_id == "new"
    assert [item["model"] for item in validators] == ["new"]


def test_selection_is_null_when_no_selected_line(tmp_path):
    ticket_job(tmp_path, "one", usage=[
        entry("validator:security", "recorded-model", 1),
    ], log="    security: started (model recorded-model)\n")
    job_id, validators = validators_for_task(tmp_path, PLAN, TASK)
    assert job_id == "one"
    assert validators == [{
        "id": "security", "category": None, "model": "recorded-model",
        "decided_by": None, "probability": None, "outcome": None,
    }]


def test_job_id_is_newest_ticket_job_and_null_when_none(tmp_path):
    ticket_job(tmp_path, "first", timestamp=10)
    ticket_job(tmp_path, "second", timestamp=20)
    ticket_job(tmp_path, "other-plan", timestamp=30, plan="other")
    assert validators_for_task(tmp_path, PLAN, TASK)[0] == "second"
    assert validators_for_task(tmp_path, PLAN, "9.9_missing") == (None, [])
    assert validators_for_task(tmp_path, PLAN, "../" + TASK) == (None, [])


def test_missing_or_malformed_files_yield_empty_values_without_raising(tmp_path):
    assert validators_for_task(tmp_path, PLAN, TASK) == (None, [])
    write_protocol(tmp_path, [{"validator_id": "adr", "validator_type": "architecture"}])
    (tmp_path / ".snodo" / "protocol.yml").write_text("validators: [broken\n", encoding="utf-8")
    bad = ticket_job(tmp_path, "bad", timestamp=2)
    (bad / "state.json").write_text("{broken", encoding="utf-8")
    (bad / "stdout.log").write_text("not a selection line\n", encoding="utf-8")
    broken_meta = write_job(tmp_path, "broken-meta", {"task_id": TASK}, timestamp=5)
    (broken_meta / "task.json").write_text("{broken", encoding="utf-8")
    job_id, validators = validators_for_task(tmp_path, PLAN, TASK)
    assert job_id == "bad"
    assert validators == []


def test_byte_cap_honoured_on_oversized_log(tmp_path):
    log = selected_line("lost", "old-model") + "\n" + ("x" * MAX_LOG_BYTES) + "\n" \
        + selected_line("kept", "new-model") + "\n"
    ticket_job(tmp_path, "long", log=log, timestamp=1)
    _, validators = validators_for_task(tmp_path, PLAN, TASK)
    assert validators == [{
        "id": "kept", "category": None, "model": "new-model",
        "decided_by": "jev", "probability": None, "outcome": None,
    }]


def test_large_queue_log_reads_head_segment(tmp_path):
    log = "\n".join([
        "Plan: plan",
        "Wave 1:",
        "  [1.1_ticket] executing...",
        selected_line("security", "big-model", p=0.5),
        "x" * (300 * 1024),
    ])
    run_job(tmp_path, "queue", log)
    _, validators = validators_for_task(tmp_path, PLAN, TASK)
    assert validators == [{
        "id": "security", "category": None, "model": "big-model",
        "decided_by": "jev", "probability": 0.5, "outcome": None,
    }]


def test_queue_log_for_other_plan_is_ignored_and_symlink_is_contained(tmp_path):
    log = "\n".join([
        "Plan: other",
        "  [1.1_ticket] executing...",
        selected_line("security", "wrong-plan"),
    ])
    run_job(tmp_path, "queue", log)
    assert validators_for_task(tmp_path, PLAN, TASK) == (None, [])
    outside = tmp_path / "outside.log"
    outside.write_text(selected_line("security", "secret"), encoding="utf-8")
    directory = ticket_job(tmp_path, "link", timestamp=5)
    (directory / "stdout.log").symlink_to(outside)
    job_id, validators = validators_for_task(tmp_path, PLAN, TASK)
    assert job_id == "link"
    assert validators == []


def test_newer_run_log_beats_older_ticket_job_and_vice_versa(tmp_path):
    ticket_job(tmp_path, "ticket", timestamp=10, log=selected_line("security", "ticket-model"))
    log = "\n".join([
        "Plan: plan",
        "  [1.1_ticket] executing...",
        selected_line("security", "run-model", p=0.85),
    ])
    run_job(tmp_path, "run", log, timestamp=20)
    _, validators = validators_for_task(tmp_path, PLAN, TASK)
    assert validators[0]["model"] == "run-model"
    assert validators[0]["probability"] == 0.85

    run_job(tmp_path, "old-run", log, timestamp=5)
    ticket_job(tmp_path, "later-ticket", timestamp=30, log=selected_line("security", "later-model"))
    job_id, validators = validators_for_task(tmp_path, PLAN, TASK)
    assert job_id == "later-ticket"
    assert validators[0]["model"] == "later-model"
    assert validators[0]["probability"] is None
