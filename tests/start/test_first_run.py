import json
import subprocess

import pytest

from snodo.start.first_run import (
    FINISHED,
    GOING_ON,
    STILL_TO_COME,
    first_run_outcome,
    first_run_progress,
    start_first_task,
)
from snodo.start.memory import StartMemory, load_start, protocol_fingerprint, save_start
from snodo.start.steps import read_steps


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Give each test its own snodo home and git identity."""
    home = tmp_path / "snodo-home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    fake_home = tmp_path / "user-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake_home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(fake_home / ".gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("SNODO_BASE_BRANCH", raising=False)
    for variable in (
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
        "EMAIL",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "GEMINI_API_KEY",
        "DEEPSEEK_API_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)
    return home


def run_git(cwd, *args):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def make_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    run_git(path, "init", "-b", "main")
    run_git(path, "config", "user.name", "Test Person")
    run_git(path, "config", "user.email", "test@example.com")
    (path / "README.md").write_text("# Test\n", encoding="utf-8")
    run_git(path, "add", "-A")
    run_git(path, "commit", "-m", "Initial commit")
    return path


def make_project(tmp_path):
    repo = make_repo(tmp_path / "project")
    snodo_dir = repo / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text(
        "protocol_id: solo\ninitial_mode: producer\n", encoding="utf-8"
    )
    (snodo_dir / "state.json").write_text(
        json.dumps({"current_mode": "producer"}), encoding="utf-8"
    )
    return repo


def write_job(
    project,
    job_id="j_abc123",
    task_id="task_demo",
    *,
    status="running",
    description="PROMPT_TEXT_MUST_NOT_APPEAR",
    error=None,
):
    job_dir = project / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    task = {
        "description": description,
        "task_id": task_id,
        "protocol": ".snodo/protocol.yml",
        "mode": "producer",
    }
    state = {
        "status": status,
        "created_at": 1000.0,
        "started_at": 1000.0 if status != "queued" else None,
        "completed_at": 2000.0 if status in {"completed", "failed", "unmerged", "cancelled"} else None,
        "exit_code": 0 if status == "completed" else (1 if status == "failed" else None),
    }
    if error is not None:
        state["error"] = error
    (job_dir / "task.json").write_text(json.dumps(task), encoding="utf-8")
    (job_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
    return job_dir


def write_events(project, events, *, append=False):
    path = project / ".snodo" / "audit.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if append else "w"
    with path.open(mode, encoding="utf-8") as stream:
        for number, (event_type, data) in enumerate(events):
            record = {
                "sequence": number,
                "timestamp": f"2026-12-29T10:00:{number:02d}+00:00",
                "event_type": event_type,
                "project_id": "test",
                "data": {"op": event_type, **data},
            }
            stream.write(json.dumps(record) + "\n")
    return path


def make_change_branch(repo, branch, filename="hello.py", lines=1):
    run_git(repo, "checkout", "-b", branch)
    body = "".join(f"print('line {index}')\n" for index in range(lines))
    (repo / filename).write_text(body, encoding="utf-8")
    run_git(repo, "add", filename)
    run_git(repo, "commit", "-m", "Add change")
    run_git(repo, "checkout", "main")


def merge_change_branch(repo, branch):
    base_sha = run_git(repo, "rev-parse", "HEAD").stdout.strip()
    run_git(repo, "merge", "--no-ff", "-m", f"Merge {branch}", branch)
    merge_sha = run_git(repo, "rev-parse", "HEAD").stdout.strip()
    run_git(repo, "branch", "-d", branch)
    return base_sha, merge_sha


def validation(phase, results, outcome="passed", task_ref="task_demo"):
    return (
        "validate",
        {
            "task_ref": task_ref,
            "phase": phase,
            "results": results,
            "outcome": outcome,
            "validators_invoked": [result["validator_id"] for result in results],
        },
    )


def passing_results():
    return [
        {"validator_id": "quality", "severity": "pass", "justification": "Tests passed."},
        {"validator_id": "acceptance", "severity": "pass", "justification": "All met."},
    ]


def states(progress):
    return [stage.state for stage in progress.stages]


def test_run_in_each_of_its_five_stages(env, tmp_path):
    repo = make_project(tmp_path)
    write_job(repo, status="running")

    progress = first_run_progress(repo, "j_abc123")
    assert progress.try_number == 1
    assert states(progress) == [
        GOING_ON,
        STILL_TO_COME,
        STILL_TO_COME,
        STILL_TO_COME,
        STILL_TO_COME,
    ]

    write_events(repo, [validation("pre_execute", [{"validator_id": "security", "severity": "pass", "justification": "Fine."}])])
    progress = first_run_progress(repo, "j_abc123")
    assert states(progress) == [
        FINISHED,
        GOING_ON,
        STILL_TO_COME,
        STILL_TO_COME,
        STILL_TO_COME,
    ]
    assert progress.stages[0].fact == "checks passed"

    write_events(
        repo,
        [
            validation("pre_execute", [{"validator_id": "security", "severity": "pass", "justification": "Fine."}]),
            ("dispatch", {"task_ref": "task_demo", "artifacts_count": 2}),
        ],
    )
    progress = first_run_progress(repo, "j_abc123")
    assert states(progress) == [
        FINISHED,
        FINISHED,
        GOING_ON,
        STILL_TO_COME,
        STILL_TO_COME,
    ]
    assert progress.stages[1].fact == "2 files changed"

    write_events(
        repo,
        [
            validation("pre_execute", [{"validator_id": "security", "severity": "pass", "justification": "Fine."}]),
            ("dispatch", {"task_ref": "task_demo", "artifacts_count": 2}),
            (
                "verification_executed",
                {
                    "task_ref": "task_demo",
                    "command": "python -m unittest",
                    "outcome": "pass",
                    "returncode": 0,
                },
            ),
        ],
    )
    progress = first_run_progress(repo, "j_abc123")
    assert states(progress) == [
        FINISHED,
        FINISHED,
        FINISHED,
        GOING_ON,
        STILL_TO_COME,
    ]
    assert "tests passed" in progress.stages[2].fact

    write_events(
        repo,
        [
            validation("pre_execute", [{"validator_id": "security", "severity": "pass", "justification": "Fine."}]),
            ("dispatch", {"task_ref": "task_demo", "artifacts_count": 2}),
            (
                "verification_executed",
                {
                    "task_ref": "task_demo",
                    "command": "python -m unittest",
                    "outcome": "pass",
                    "returncode": 0,
                },
            ),
            validation("post_execute", passing_results()),
            ("task_complete", {"task_ref": "task_demo", "artifacts": ["a.py", "b.py"]}),
        ],
    )
    progress = first_run_progress(repo, "j_abc123")
    assert states(progress) == [
        FINISHED,
        FINISHED,
        FINISHED,
        FINISHED,
        GOING_ON,
    ]
    assert progress.stages[1].fact == "changed a.py, b.py"
    assert progress.stages[3].fact == "the task was met"
    assert progress.stages[4].fact == ""


def test_run_that_passed_at_once(env, tmp_path, capsys):
    repo = make_project(tmp_path)
    branch = "task/task_demo/add-greeting"
    make_change_branch(repo, branch, "hello.py")
    base_sha, merge_sha = merge_change_branch(repo, branch)
    write_job(repo, status="completed")
    write_events(
        repo,
        [
            ("task_classified", {"task_ref": "task_demo", "flow_type": "feature"}),
            validation("pre_execute", [{"validator_id": "security", "severity": "pass", "justification": "Fine."}]),
            ("dispatch", {"task_ref": "task_demo", "artifacts_count": 1}),
            (
                "verification_executed",
                {
                    "task_ref": "task_demo",
                    "command": "python -m unittest",
                    "outcome": "pass",
                    "returncode": 0,
                },
            ),
            validation("post_execute", passing_results()),
            ("task_complete", {"task_ref": "task_demo", "artifacts": ["hello.py"]}),
            (
                "task_merged",
                {
                    "task_ref": "task_demo",
                    "branch": branch,
                    "target_branch": "main",
                    "base_sha": base_sha,
                    "merge_sha": merge_sha,
                },
            ),
        ],
    )

    outcome = first_run_outcome(repo, "j_abc123")
    progress = first_run_progress(repo, "j_abc123")

    assert outcome.ended is True
    assert outcome.merged is True
    assert outcome.merged_into == "main"
    assert outcome.merged_into == "main"
    assert outcome.headline == "Done on the first try"
    assert outcome.tries == (outcome.tries[0],)
    assert outcome.tries[0].checks == ()
    assert outcome.next_command is None
    assert outcome.diff is not None
    assert "hello.py" in outcome.diff.patch
    assert "hello.py" in outcome.diff.stat
    assert outcome.diff.truncated is False
    assert outcome.diff.command == f"git diff {base_sha[:7]} {merge_sha[:7]}"
    printed = subprocess.run(
        outcome.diff.command.split(),
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    assert printed.stdout == outcome.diff.patch
    assert states(progress) == [FINISHED] * 5
    assert progress.ended is True
    assert "PROMPT_TEXT_MUST_NOT_APPEAR" not in repr(outcome)
    assert "PROMPT_TEXT_MUST_NOT_APPEAR" not in repr(progress)
    assert str(repo) not in repr(outcome)
    assert str(repo) not in repr(progress)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""


def test_sent_back_once_by_acceptance_then_merged(env, tmp_path):
    repo = make_project(tmp_path)
    root = "task_demo"
    fix = "task_demo_fix_1"
    branch = "task/task_demo_fix_1/greeting"
    make_change_branch(repo, branch, "greeting.py")
    write_job(repo, status="completed")
    long_words = "The greeting is missing a test. " + "It should also be documented. " * 12
    write_events(
        repo,
        [
            validation("pre_execute", [{"validator_id": "security", "severity": "pass", "justification": "Fine."}], task_ref=root),
            ("dispatch", {"task_ref": root, "artifacts_count": 1}),
            (
                "verification_executed",
                {"task_ref": root, "command": "python -m unittest", "outcome": "pass", "returncode": 0},
            ),
            validation(
                "post_execute",
                [
                    {"validator_id": "quality", "severity": "pass", "justification": "Tests passed."},
                    {"validator_id": "acceptance", "severity": "warn", "justification": long_words},
                ],
                outcome="recovery",
                task_ref=root,
            ),
            ("subtask_spawned", {"parent_ref": root, "task_ref": fix}),
            validation("pre_execute", [{"validator_id": "security", "severity": "pass", "justification": "Fine."}], task_ref=fix),
            ("dispatch", {"task_ref": fix, "artifacts_count": 1}),
            (
                "verification_executed",
                {"task_ref": fix, "command": "python -m unittest", "outcome": "pass", "returncode": 0},
            ),
            validation("post_execute", passing_results(), task_ref=fix),
            ("task_complete", {"task_ref": fix, "artifacts": ["greeting.py"]}),
            (
                "task_merged",
                {
                    "task_ref": fix,
                    "branch": branch,
                    "target_branch": "main",
                    "merge_sha": "b" * 40,
                },
            ),
        ],
    )

    outcome = first_run_outcome(repo, "j_abc123")
    progress = first_run_progress(repo, "j_abc123")

    assert outcome.headline == "Done on try number 2"
    assert outcome.merged is True
    assert outcome.merged_into == "main"
    assert [item.number for item in outcome.tries] == [1, 2]
    first = outcome.tries[0]
    assert first.sent_back is True
    assert len(first.checks) == 1
    assert first.checks[0].name == "acceptance"
    assert first.checks[0].said.endswith(".")
    assert len(first.checks[0].said) <= 220
    assert "documented." in first.checks[0].said
    assert outcome.tries[1].checks == ()
    assert progress.try_number == 2
    assert progress.try_label == "Second try"
    assert states(progress) == [FINISHED] * 5
    assert str(repo) not in repr(outcome)


def test_run_stopped_before_coding(env, tmp_path):
    repo = make_project(tmp_path)
    write_job(repo, status="failed")
    write_events(
        repo,
        [
            ("task_classified", {"task_ref": "task_demo"}),
            validation(
                "pre_execute",
                [
                    {
                        "validator_id": "security",
                        "severity": "blocker",
                        "justification": "The task asks to change a protected file in /private/tmp/secret/config.yml.",
                    }
                ],
                outcome="blocked",
            ),
            (
                "halt",
                {
                    "task_ref": "task_demo",
                    "reason": "Post-execute validation failed: security said no.",
                    "blocker_validators": ["security"],
                },
            ),
        ],
    )

    outcome = first_run_outcome(repo, "j_abc123")
    progress = first_run_progress(repo, "j_abc123")

    assert outcome.ended is True
    assert outcome.merged is False
    assert outcome.headline.startswith("Not done:")
    assert "security" in outcome.headline
    assert "protected file" in outcome.headline
    assert outcome.next_command == "snodo start"
    assert outcome.diff is None
    assert len(outcome.tries) == 1
    assert outcome.tries[0].checks[0].name == "security"
    assert outcome.tries[0].checks[0].said.endswith("config.yml.")
    assert "/private/tmp" not in repr(outcome)
    assert "PROMPT_TEXT_MUST_NOT_APPEAR" not in repr(outcome)
    assert states(progress) == [
        FINISHED,
        STILL_TO_COME,
        STILL_TO_COME,
        STILL_TO_COME,
        STILL_TO_COME,
    ]
    assert progress.ended is True


def test_run_that_could_not_start(env, tmp_path):
    repo = make_project(tmp_path)
    write_job(
        repo,
        status="failed",
        error="Cannot submit job: fatal: unborn HEAD in /private/tmp/hidden/project",
    )

    outcome = first_run_outcome(repo, "j_abc123")
    progress = first_run_progress(repo, "j_abc123")

    assert outcome.ended is True
    assert outcome.merged is False
    assert outcome.headline.startswith("Not done:")
    assert "unborn HEAD" in outcome.reason
    assert outcome.next_command == "snodo start"
    assert outcome.diff is None
    assert "/private/tmp" not in repr(outcome)
    assert states(progress) == [STILL_TO_COME] * 5
    assert progress.ended is True


def test_job_still_running_with_half_written_files(env, tmp_path):
    repo = make_project(tmp_path)
    write_job(repo, status="running")
    audit = write_events(
        repo,
        [
            validation("pre_execute", [{"validator_id": "security", "severity": "pass", "justification": "Fine."}]),
            ("dispatch", {"task_ref": "task_demo", "artifacts_count": 1}),
        ],
    )
    with audit.open("a", encoding="utf-8") as stream:
        stream.write('{"event_type": "validate", "data": {"task_ref": "task_de')
    task_dir = repo / ".snodo" / "tasks" / "task_demo"
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text('{"status": "run', encoding="utf-8")

    progress = first_run_progress(repo, "j_abc123")

    assert progress.ended is False
    assert progress.try_number == 1
    assert states(progress) == [
        FINISHED,
        FINISHED,
        GOING_ON,
        STILL_TO_COME,
        STILL_TO_COME,
    ]
    assert progress.current_stage is not None
    assert progress.current_stage.id == "tests"


def test_refused_second_start_and_memory_is_kept(env, tmp_path, monkeypatch):
    repo = make_project(tmp_path)
    save_start(
        StartMemory(
            project=str(repo),
            starter="dotgap",
            job=None,
            models_checked_at=123.5,
            models_fingerprint="abc123",
        )
    )
    calls = []

    def fake_submit(self, task_args):
        calls.append(task_args)
        job_id = "j_newjob123456"
        job_dir = self.jobs_dir / job_id
        job_dir.mkdir(parents=True)
        (job_dir / "task.json").write_text(
            json.dumps({**task_args, "task_id": "task_demo"}), encoding="utf-8"
        )
        (job_dir / "state.json").write_text(
            json.dumps(
                {
                    "status": "running",
                    "created_at": 1.0,
                    "started_at": 1.0,
                    "completed_at": None,
                }
            ),
            encoding="utf-8",
        )
        return job_id

    monkeypatch.setattr("snodo.jobs.JobManager.submit", fake_submit)

    first = start_first_task(repo, "Add the first feature")
    assert first.started is True
    assert first.job_id == "j_newjob123456"
    assert len(calls) == 1
    assert calls[0]["description"] == "Add the first feature"
    assert str(repo) not in repr(first)
    assert "Add the first feature" not in repr(first)
    memory = load_start()
    assert memory.job == "j_newjob123456"
    assert memory.starter == "dotgap"
    assert memory.models_checked_at == 123.5
    assert memory.models_fingerprint == "abc123"

    second = start_first_task(repo, "Try a different task")
    assert second.started is False
    assert second.started is False
    assert second.job_id == "j_newjob123456"
    assert "still running" in second.reason
    assert len(calls) == 1


def test_start_keeps_trust_answer_starter_and_model_check(env, tmp_path, monkeypatch):
    repo = make_project(tmp_path)
    trusted = str(repo.resolve())
    save_start(
        StartMemory(
            project=trusted,
            starter="dotgap",
            job=None,
            models_checked_at=123.5,
            models_fingerprint="abc123",
            trusted_project=trusted,
            trusted_fingerprint="trust-fingerprint",
        )
    )
    monkeypatch.setattr(
        "snodo.jobs.JobManager.submit",
        lambda self, task_args: "j_newjob123456",
    )

    result = start_first_task(repo, "Add the first feature")

    assert result.started is True
    memory = load_start()
    assert memory.project == trusted
    assert memory.job == "j_newjob123456"
    assert memory.starter == "dotgap"
    assert memory.models_checked_at == 123.5
    assert memory.models_fingerprint == "abc123"
    assert memory.trusted_project == trusted
    assert memory.trusted_fingerprint == "trust-fingerprint"


def test_house_rules_of_cloned_project_stays_done_after_first_start(env, tmp_path, monkeypatch):
    repo = make_repo(tmp_path / "cloned")
    snodo_dir = repo / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text(
        "protocol_id: solo\ninitial_mode: producer\n", encoding="utf-8"
    )
    assert not (snodo_dir / "state.json").exists()
    save_start(
        StartMemory(
            project=str(repo.resolve()),
            trusted_project=str(repo.resolve()),
            trusted_fingerprint=protocol_fingerprint(repo),
        )
    )
    monkeypatch.setattr(
        "snodo.jobs.JobManager.submit",
        lambda self, task_args: "j_newjob123456",
    )

    result = start_first_task(repo, "Add the first feature")

    assert result.started is True
    rules = next(item for item in read_steps() if item.id == "house_rules")
    assert rules.done is True


def test_trust_answer_for_another_project_does_not_count(env, tmp_path, monkeypatch):
    first = make_project(tmp_path / "first")
    second = make_project(tmp_path / "second")
    for name in ("protocol.yml", "state.json"):
        (second / ".snodo" / name).unlink()
    (second / ".snodo" / "protocol.yml").write_text(
        "protocol_id: solo\ninitial_mode: producer\n", encoding="utf-8"
    )
    trusted = str(first.resolve())
    save_start(
        StartMemory(
            project=trusted,
            trusted_project=trusted,
            trusted_fingerprint=protocol_fingerprint(first),
        )
    )
    monkeypatch.setattr(
        "snodo.jobs.JobManager.submit",
        lambda self, task_args: "j_newjob123456",
    )

    result = start_first_task(second, "Add the first feature")

    assert result.started is True
    memory = load_start()
    assert memory.project == str(second.resolve())
    assert memory.trusted_project == trusted
    rules = next(item for item in read_steps() if item.id == "house_rules")
    assert rules.done is False


def test_start_refuses_folder_that_is_not_a_project(env, tmp_path):
    folder = tmp_path / "plain"
    folder.mkdir()

    result = start_first_task(folder, "Add a feature")

    assert result.started is False
    assert "not a snodo project" in result.reason
    assert str(folder) not in repr(result)
    assert load_start().job is None


def test_long_diff_is_shortened_with_the_full_command(env, tmp_path):
    repo = make_project(tmp_path)
    branch = "task/task_demo/long-change"
    make_change_branch(repo, branch, "long.py", lines=120)
    base_sha, merge_sha = merge_change_branch(repo, branch)
    write_job(repo, status="completed")
    write_events(
        repo,
        [
            validation("pre_execute", [{"validator_id": "security", "severity": "pass", "justification": "Fine."}]),
            ("dispatch", {"task_ref": "task_demo", "artifacts_count": 1}),
            (
                "verification_executed",
                {"task_ref": "task_demo", "command": "python -m unittest", "outcome": "pass", "returncode": 0},
            ),
            validation("post_execute", passing_results()),
            ("task_complete", {"task_ref": "task_demo", "artifacts": ["long.py"]}),
            (
                "task_merged",
                {
                    "task_ref": "task_demo",
                    "branch": branch,
                    "target_branch": "main",
                    "base_sha": base_sha,
                    "merge_sha": merge_sha,
                },
            ),
        ],
    )

    outcome = first_run_outcome(repo, "j_abc123", max_diff_lines=10)

    assert outcome.diff is not None
    assert outcome.diff.truncated is True
    assert len(outcome.diff.patch.splitlines()) == 10
    assert outcome.diff.command == f"git diff {base_sha[:7]} {merge_sha[:7]}"
    full = subprocess.run(
        outcome.diff.command.split(),
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "\n".join(full.splitlines()[:10]) == outcome.diff.patch
    assert len(full.splitlines()) > 10


def test_merged_task_without_commit_ids_has_no_diff(env, tmp_path):
    repo = make_project(tmp_path)
    branch = "task/task_demo/no-ids"
    make_change_branch(repo, branch, "hello.py")
    merge_change_branch(repo, branch)
    write_job(repo, status="completed")
    write_events(
        repo,
        [
            (
                "task_merged",
                {
                    "task_ref": "task_demo",
                    "branch": branch,
                    "target_branch": "main",
                },
            ),
        ],
    )

    outcome = first_run_outcome(repo, "j_abc123")

    assert outcome.ended is True
    assert outcome.merged is True
    assert outcome.diff is None


def test_merged_task_with_unknown_commit_ids_has_no_diff(env, tmp_path):
    repo = make_project(tmp_path)
    branch = "task/task_demo/unknown-ids"
    make_change_branch(repo, branch, "hello.py")
    merge_change_branch(repo, branch)
    write_job(repo, status="completed")
    write_events(
        repo,
        [
            (
                "task_merged",
                {
                    "task_ref": "task_demo",
                    "branch": branch,
                    "target_branch": "main",
                    "base_sha": "a" * 40,
                    "merge_sha": "b" * 40,
                },
            ),
        ],
    )

    outcome = first_run_outcome(repo, "j_abc123")

    assert outcome.merged is True
    assert outcome.diff is None


def test_merged_task_with_non_hex_commit_ids_has_no_diff(env, tmp_path):
    repo = make_project(tmp_path)
    branch = "task/task_demo/bad-ids"
    make_change_branch(repo, branch, "hello.py")
    merge_change_branch(repo, branch)
    write_job(repo, status="completed")
    write_events(
        repo,
        [
            (
                "task_merged",
                {
                    "task_ref": "task_demo",
                    "branch": branch,
                    "target_branch": "main",
                    "base_sha": "--output=/tmp/escaped",
                    "merge_sha": "HEAD~1",
                },
            ),
        ],
    )

    outcome = first_run_outcome(repo, "j_abc123")

    assert outcome.merged is True
    assert outcome.diff is None


def test_unmerged_task_keeps_its_branch_diff_and_command(env, tmp_path):
    repo = make_project(tmp_path)
    branch = "task/task_demo/unmerged-change"
    make_change_branch(repo, branch, "hello.py")
    write_job(repo, status="unmerged")
    write_events(
        repo,
        [
            (
                "task_unmerged",
                {
                    "task_ref": "task_demo",
                    "branch": branch,
                    "reason": "The work was not merged.",
                },
            ),
        ],
    )

    outcome = first_run_outcome(repo, "j_abc123")

    assert outcome.ended is True
    assert outcome.merged is False
    assert outcome.diff is not None
    assert "hello.py" in outcome.diff.patch
    assert outcome.diff.truncated is False
    assert outcome.diff.command == "snodo task show task_demo --diff --max-diff-lines 0"
