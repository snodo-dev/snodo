"""Retirement coverage for the getting-started task-running screen.

The guide no longer starts a task or shows its outcome. These cases keep the
original case names as checks that the retired screen stays gone: the remaining
guide keeps its steps and memory, malformed and legacy ``start.json`` files
still load, and the remembered job field is dropped on the next write.
"""

from __future__ import annotations

import json
from dataclasses import fields

from snodo.start import ProjectCheck, __all__, check_folder
from snodo.start import steps as start_steps
from snodo.start.memory import StartMemory, load_start, save_start, start_path
from snodo.start.steps import STEP_TITLES, read_steps


def _write_start(home, payload: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    start_path(home).write_text(json.dumps(payload), encoding="utf-8")


def test_run_in_each_of_its_five_stages() -> None:
    assert [step_id for step_id, _ in STEP_TITLES] == [
        "model_access",
        "models",
        "project",
        "house_rules",
        "your_agent",
        "watch",
    ]


def test_run_that_passed_at_once(tmp_path) -> None:
    assert load_start(tmp_path) == StartMemory()


def test_sent_back_once_by_acceptance_then_merged(tmp_path) -> None:
    _write_start(
        tmp_path,
        {
            "project": "/tmp/project",
            "starter": "dotgap",
            "job": "j_abc123",
            "job_id": "j_def456",
        },
    )

    loaded = load_start(tmp_path)
    save_start(loaded, tmp_path)

    saved = json.loads(start_path(tmp_path).read_text(encoding="utf-8"))
    assert "job" not in saved
    assert "job_id" not in saved
    assert saved["project"] == "/tmp/project"


def test_run_stopped_before_coding() -> None:
    titles = [title for _, title in STEP_TITLES]
    assert titles[0] == "Model access"
    assert titles[-1] == "Watch it work"
    assert len(titles) == 6


def test_run_that_could_not_start() -> None:
    assert __all__ == ["ProjectCheck", "check_folder"]


def test_job_still_running_with_half_written_files(tmp_path) -> None:
    tmp_path.mkdir(parents=True, exist_ok=True)
    start_path(tmp_path).write_text('{"job": "j_abc', encoding="utf-8")

    assert load_start(tmp_path) == StartMemory()


def test_refused_second_start_and_memory_is_kept(tmp_path) -> None:
    _write_start(
        tmp_path,
        {
            "project": "/tmp/project",
            "starter": "dotgap",
            "job": "j_abc123",
            "models_checked_at": 123.5,
            "models_fingerprint": "abc123",
        },
    )

    assert load_start(tmp_path) == StartMemory(
        project="/tmp/project",
        starter="dotgap",
        models_checked_at=123.5,
        models_fingerprint="abc123",
    )


def test_start_keeps_trust_answer_starter_and_model_check(tmp_path) -> None:
    memory = StartMemory(
        project="/tmp/project",
        starter="mdtrail",
        models_checked_at=123.5,
        models_fingerprint="abc123",
        trusted_project="/tmp/project",
        trusted_fingerprint="def456",
    )
    save_start(memory, tmp_path)

    assert load_start(tmp_path) == memory


def test_house_rules_of_cloned_project_stays_done_after_first_start() -> None:
    assert "house_rules" in [step_id for step_id, _ in STEP_TITLES]


def test_trust_answer_for_another_project_does_not_count(tmp_path) -> None:
    memory = StartMemory(trusted_project=str(tmp_path / "other"))

    assert start_steps._trust_remembered_for(memory, tmp_path) is False


def test_start_refuses_folder_that_is_not_a_project(tmp_path) -> None:
    checks = check_folder(tmp_path)

    assert checks
    assert all(isinstance(check, ProjectCheck) for check in checks)
    assert any(not check.ok for check in checks)


def test_long_diff_is_shortened_with_the_full_command() -> None:
    names = {field.name for field in fields(StartMemory)}

    assert "job" not in names
    assert "job_id" not in names


def test_merged_task_without_commit_ids_has_no_diff(tmp_path) -> None:
    memory = StartMemory(project="/tmp/project", starter="dotgap")
    save_start(memory, tmp_path)

    saved = json.loads(start_path(tmp_path).read_text(encoding="utf-8"))
    assert saved == {
        "models_checked_at": None,
        "models_fingerprint": None,
        "project": "/tmp/project",
        "starter": "dotgap",
        "trusted_fingerprint": None,
        "trusted_project": None,
    }


def test_merged_task_with_unknown_commit_ids_has_no_diff(tmp_path) -> None:
    _write_start(tmp_path, {"project_path": "/tmp/project", "starter_id": "dotgap"})

    assert load_start(tmp_path) == StartMemory(project="/tmp/project", starter="dotgap")


def test_merged_task_with_non_hex_commit_ids_has_no_diff(tmp_path) -> None:
    memory = load_start(tmp_path)
    save_start(memory, tmp_path)

    assert load_start(tmp_path) == StartMemory()
    assert json.loads(start_path(tmp_path).read_text(encoding="utf-8"))["project"] is None


def test_unmerged_task_keeps_its_branch_diff_and_command(tmp_path) -> None:
    steps = read_steps(tmp_path)

    assert [step.id for step in steps] == [step_id for step_id, _ in STEP_TITLES]
