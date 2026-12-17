"""Tests for the logs command and logs watch functionality.

FILE: tests/cli/test_logs_cmd.py
"""

import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from snodo.cli.commands.logs_cmd import logs_command


def test_logs_watch_drain_loop(capsys):
    """Test that logs --watch runs the drain loop and outputs all remaining lines when status becomes terminal."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_test"
        job_dir.mkdir(parents=True)
        log_file = job_dir / "stdout.log"
        # Write some initial lines
        log_file.write_text("line1\nline2\n")

        # Mock the require_project_root to return our tmp_dir
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            mock_manager = MagicMock()
            # mock_manager._job_dir returns the correct dir
            mock_manager._job_dir.return_value = job_dir

            # To verify the drain loop runs, we append "line3\n" to the file
            # during the mock get_status call and return completed.
            def mock_get_status(job_id):
                log_file.write_text("line1\nline2\nline3\n")
                return {"status": "completed"}

            mock_manager.get_status.side_effect = mock_get_status

            with patch("snodo.jobs.JobManager", return_value=mock_manager):
                args = SimpleNamespace(composite_id="j_test", watch=True)
                result = logs_command(args)

                assert result == 0
                out = capsys.readouterr().out
                # First pass reads "line1" and "line2".
                # When get_status is called, it writes "line3".
                # The drain loop should read "line3" before exiting.
                assert "line1" in out
                assert "line2" in out
                assert "line3" in out


def test_job_with_no_output_reports_rather_than_blocking(capsys):
    """Test that a job with no output reports '(no stdout output)' rather than blocking."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_empty"
        job_dir.mkdir(parents=True)
        log_file = job_dir / "stdout.log"
        log_file.write_text("")  # 0 bytes

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            mock_manager = MagicMock()
            mock_manager._job_dir.return_value = job_dir
            mock_manager.get_status.return_value = {"status": "completed", "exit_code": 0}

            with patch("snodo.jobs.JobManager", return_value=mock_manager):
                args = SimpleNamespace(composite_id="j_empty", watch=True)
                result = logs_command(args)

                assert result == 0
                out = capsys.readouterr().out
                assert "(no stdout output)" in out


def test_job_with_no_output_missing_file_reports_rather_than_blocking(capsys):
    """Test that a completed job whose stdout.log was never created reports '(no stdout output)'."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_nofile"
        job_dir.mkdir(parents=True)
        # stdout.log does not exist

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            mock_manager = MagicMock()
            mock_manager._job_dir.return_value = job_dir
            mock_manager.get_status.return_value = {"status": "completed", "exit_code": 0}

            with patch("snodo.jobs.JobManager", return_value=mock_manager):
                args = SimpleNamespace(composite_id="j_nofile", watch=True)
                result = logs_command(args)

                assert result == 0
                out = capsys.readouterr().out
                assert "(no stdout output)" in out


def test_task_job_finished_prints_its_stdout(capsys):
    """A finished task job is the operator's captured command output."""
    import json

    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_task_finished"
        job_dir.mkdir(parents=True)
        (job_dir / "task.json").write_text(json.dumps({
            "task_id": "1.1_build", "description": "Build the service",
        }))
        (job_dir / "state.json").write_text(json.dumps({
            "status": "completed", "exit_code": 0,
        }))
        (job_dir / "stdout.log").write_text("build started\nbuild complete\n")

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            assert logs_command(SimpleNamespace(
                composite_id="j_task_finished", watch=False,
            )) == 0

    assert capsys.readouterr().out == "build started\nbuild complete\n"


def test_task_job_text_logs_end_with_ordered_usage_including_failed_calls(capsys):
    import json

    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_usage"
        job_dir.mkdir(parents=True)
        (job_dir / "task.json").write_text(json.dumps({"task_id": "1.1_usage"}))
        (job_dir / "state.json").write_text(json.dumps({
            "status": "completed",
            "usage": [
                {"role": "validator:adr", "input_tokens": 10, "output_tokens": 2, "duration_ms": 1000},
                {"role": "coder", "input_tokens": 20, "output_tokens": 4, "duration_ms": 2000, "outcome": "failed"},
                {"role": "validator:adr", "input_tokens": 5, "output_tokens": 1, "duration_ms": 500},
            ],
        }))
        (job_dir / "stdout.log").write_text("job output\n")

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            assert logs_command(SimpleNamespace(
                composite_id="j_usage", watch=False, token_stats=True,
            )) == 0

    out = capsys.readouterr().out
    assert out.startswith("job output\n")
    assert out.endswith(
        "Usage: role | input tokens | output tokens | model time / wall time | output tok/s\n"
        "validator:adr: 15 | 3 | 1.5s | 2.0 C\n"
        "coder: 20 | 4 | 2.0s | 2.0 C\n"
        "total: 35 | 7 | 3.5s | 2.0 C\n"
    )


def test_task_job_usage_table_is_off_by_default(capsys):
    import json

    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_usage_default"
        job_dir.mkdir(parents=True)
        (job_dir / "task.json").write_text(json.dumps({"task_id": "1.1_usage"}))
        (job_dir / "state.json").write_text(json.dumps({
            "status": "completed",
            "usage": [{"role": "coder", "input_tokens": 10, "output_tokens": 2}],
        }))
        (job_dir / "stdout.log").write_text("job output\n")

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            assert logs_command(SimpleNamespace(
                composite_id="j_usage_default", watch=False,
            )) == 0

    out = capsys.readouterr().out
    assert out == "job output\n"
    assert "Usage:" not in out


def test_job_json_keeps_usage_fields_with_token_stats_flag_states(capsys):
    import json

    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_json_usage"
        job_dir.mkdir(parents=True)
        (job_dir / "task.json").write_text(json.dumps({"task_id": "1.1_usage"}))
        (job_dir / "state.json").write_text(json.dumps({
            "status": "completed",
            "usage": [{"role": "coder", "input_tokens": 10, "output_tokens": 2}],
        }))
        (job_dir / "stdout.log").write_text("job output\n")

        for token_stats in (False, True):
            with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
                assert logs_command(SimpleNamespace(
                    composite_id="j_json_usage", json=True, token_stats=token_stats,
                )) == 0
            payload = json.loads(capsys.readouterr().out)
            assert payload["usage"][0]["role"] == "coder"
            assert payload["totals"]["input_tokens"] == 10
            assert payload["by_role"][0]["output_tokens"] == 2


def test_task_job_without_usage_has_no_usage_table(capsys):
    import json

    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_no_usage"
        job_dir.mkdir(parents=True)
        (job_dir / "task.json").write_text(json.dumps({"task_id": "1.1_plain"}))
        (job_dir / "state.json").write_text(json.dumps({"status": "completed"}))
        (job_dir / "stdout.log").write_text("plain output\n")
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            assert logs_command(SimpleNamespace(composite_id="j_no_usage", watch=False)) == 0
    assert capsys.readouterr().out == "plain output\n"


def test_task_job_watch_appends_output_until_status_changes(capsys, monkeypatch):
    """A task watch emits new lines and stops when the on-disk state finishes."""
    import json
    from snodo.cli.commands import logs_cmd

    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_task_watch"
        job_dir.mkdir(parents=True)
        (job_dir / "task.json").write_text(json.dumps({"task_id": "1.1_watch"}))
        state_path = job_dir / "state.json"
        state_path.write_text(json.dumps({"status": "running"}))
        log_path = job_dir / "stdout.log"
        log_path.write_text("first line\n")
        polls = {"count": 0}

        def fake_sleep(_seconds):
            polls["count"] += 1
            log_path.write_text("first line\nsecond line\n")
            state_path.write_text(json.dumps({"status": "completed", "exit_code": 0}))

        monkeypatch.setattr(logs_cmd.time, "sleep", fake_sleep)
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            assert logs_command(SimpleNamespace(
                composite_id="j_task_watch", watch=True,
            )) == 0

    assert capsys.readouterr().out == "first line\nsecond line\n"
    assert polls["count"] == 1


def test_missing_job_record_is_a_cli_error(capsys):
    with tempfile.TemporaryDirectory() as tmp_dir:
        (Path(tmp_dir) / ".snodo" / "jobs").mkdir(parents=True)
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            result = logs_command(SimpleNamespace(composite_id="j_missing", watch=False))

    assert result == 1
    assert "Could not read job j_missing" in capsys.readouterr().err


def test_corrupt_job_record_is_a_cli_error(capsys):
    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_corrupt"
        job_dir.mkdir(parents=True)
        (job_dir / "task.json").write_text("{not json")
        (job_dir / "state.json").write_text('{"status": "completed"}')
        (job_dir / "stdout.log").write_text("output that must not hide corruption\n")

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            result = logs_command(SimpleNamespace(composite_id="j_corrupt", watch=False))

    assert result == 1
    assert "Could not read job j_corrupt" in capsys.readouterr().err


def test_following_plan_job_surfaces_children_progress(capsys):
    """Test that following a plan job surfaces its children's progress rather than an empty stream."""
    import json
    import yaml

    with tempfile.TemporaryDirectory() as tmp_dir:
        snodo_dir = Path(tmp_dir) / ".snodo"
        jobs_dir = snodo_dir / "jobs"
        plans_dir = snodo_dir / "plans"

        # 1. Setup plan definition
        plan_dir = plans_dir / "test_plan"
        plan_dir.mkdir(parents=True)
        plan_yml = {
            "name": "test_plan",
            "intent": "Deploy multi-task service",
            "waves": [
                {"id": 1, "depends_on": [], "tasks": ["1.1_models", "1.2_views"]},
            ],
        }
        (plan_dir / "plan.yml").write_text(yaml.dump(plan_yml))
        (plan_dir / "status.json").write_text(json.dumps({
            "tasks": {
                "1.1_models": {"status": "completed"},
                "1.2_views": {"status": "running"},
            }
        }))

        # 2. Setup plan job
        plan_job_dir = jobs_dir / "j_plan01"
        plan_job_dir.mkdir(parents=True)
        (plan_job_dir / "task.json").write_text(json.dumps({"plan_name": "test_plan"}))
        (plan_job_dir / "state.json").write_text(json.dumps({"status": "running", "job_type": "plan"}))
        (plan_job_dir / "stdout.log").write_text("")  # plan job has empty stdout!

        # 3. Setup child task jobs
        child1_dir = jobs_dir / "j_task01"
        child1_dir.mkdir(parents=True)
        (child1_dir / "task.json").write_text(json.dumps({
            "task_id": "1.1_models",
            "parent_job": "j_plan01",
        }))
        (child1_dir / "state.json").write_text(json.dumps({
            "status": "completed",
            "duration_seconds": 12.5,
            "created_at": 1000,
        }))

        child2_dir = jobs_dir / "j_task02"
        child2_dir.mkdir(parents=True)
        (child2_dir / "task.json").write_text(json.dumps({
            "task_id": "1.2_views",
            "parent_job": "j_plan01",
        }))
        (child2_dir / "state.json").write_text(json.dumps({
            "status": "running",
            "duration_seconds": None,
            "created_at": 1001,
        }))

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            from snodo.jobs import JobManager
            mgr = JobManager(tmp_dir)

            # Sequence: first check in loop transitions child2 to completed, and plan to completed
            call_count = 0

            def mock_get_status(jid):
                nonlocal call_count
                if jid == "j_plan01":
                    call_count += 1
                    if call_count >= 2:
                        return {
                            "status": "completed",
                            "job_type": "plan",
                            "exit_code": 0,
                            "task": {"plan_name": "test_plan"},
                        }
                    return {
                        "status": "running",
                        "job_type": "plan",
                        "task": {"plan_name": "test_plan"},
                    }
                return mgr.get_status(jid)

            def mock_list_jobs():
                # Child 2 completes on second call
                c2_stat = "completed" if call_count >= 2 else "running"
                return [
                    {
                        "id": "j_plan01",
                        "status": "completed" if call_count >= 2 else "running",
                        "plan": "test_plan",
                        "parent_job": "",
                        "task_ref": "",
                        "created_at": 999,
                    },
                    {
                        "id": "j_task01",
                        "status": "completed",
                        "parent_job": "j_plan01",
                        "task_ref": "1.1_models",
                        "duration_seconds": 12.5,
                        "created_at": 1000,
                    },
                    {
                        "id": "j_task02",
                        "status": c2_stat,
                        "parent_job": "j_plan01",
                        "task_ref": "1.2_views",
                        "duration_seconds": 18.0 if c2_stat == "completed" else None,
                        "created_at": 1001,
                    },
                ]

            with patch.object(JobManager, "get_status", side_effect=mock_get_status), \
                 patch.object(JobManager, "list_jobs", side_effect=mock_list_jobs), \
                 patch("time.sleep", return_value=None):

                args = SimpleNamespace(composite_id="j_plan01", watch=True)
                res = logs_command(args)

                assert res == 0
                out = capsys.readouterr().out

                # Must surface children's progress rather than an empty stream
                assert "Following plan run j_plan01" in out
                assert "1.1_models" in out
                assert "j_task01" in out
                assert "1.2_views" in out
                assert "j_task02" in out
                assert "Plan run j_plan01 finished (completed)" in out


def test_plan_job_without_watch_explains_output_in_children(capsys):
    """Test that running snodo logs on a plan job explains that output is in its children."""
    import json
    import yaml

    with tempfile.TemporaryDirectory() as tmp_dir:
        snodo_dir = Path(tmp_dir) / ".snodo"
        jobs_dir = snodo_dir / "jobs"
        plans_dir = snodo_dir / "plans"

        plan_dir = plans_dir / "auth_plan"
        plan_dir.mkdir(parents=True)
        plan_yml = {
            "name": "auth_plan",
            "intent": "Implement OAuth",
            "waves": [{"id": 1, "depends_on": [], "tasks": ["1.1_tokens"]}],
        }
        (plan_dir / "plan.yml").write_text(yaml.dump(plan_yml))
        (plan_dir / "status.json").write_text(json.dumps({
            "tasks": {"1.1_tokens": {"status": "completed"}}
        }))

        plan_job_dir = jobs_dir / "j_plan_auth"
        plan_job_dir.mkdir(parents=True)
        (plan_job_dir / "task.json").write_text(json.dumps({"plan_name": "auth_plan"}))
        (plan_job_dir / "state.json").write_text(json.dumps({"status": "completed", "job_type": "plan"}))
        (plan_job_dir / "stdout.log").write_text(
            "Plan: auth_plan\nIntent: Implement OAuth\n"
        )

        child_dir = jobs_dir / "j_token_task"
        child_dir.mkdir(parents=True)
        (child_dir / "task.json").write_text(json.dumps({
            "task_id": "1.1_tokens",
            "parent_job": "j_plan_auth",
        }))
        (child_dir / "state.json").write_text(json.dumps({
            "status": "completed",
            "duration_seconds": 10.0,
            "created_at": 1000,
        }))

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            args = SimpleNamespace(composite_id="j_plan_auth", watch=False)
            res = logs_command(args)

            assert res == 0
            out = capsys.readouterr().out
            assert "Job j_plan_auth is a plan run" in out
            assert "Output is produced by child task jobs" in out
            assert out.count("Plan: auth_plan") == 1, out
            assert out.count("Intent: Implement OAuth") == 1, out
            assert "1.1_tokens" in out
            assert "j_token_task" in out
            # A completed child needs no look, so it grows no per-child hint —
            # but the generic placeholder must never appear either.
            assert "snodo logs <child_job_id>" not in out


def test_plan_job_logs_name_the_real_child_job_instead_of_a_placeholder(capsys):
    """A plan job's log output spells out the command with the real child id,
    never a generic placeholder the reader would have to resolve themselves."""
    import json
    import yaml

    with tempfile.TemporaryDirectory() as tmp_dir:
        snodo_dir = Path(tmp_dir) / ".snodo"
        jobs_dir = snodo_dir / "jobs"
        plans_dir = snodo_dir / "plans"

        plan_dir = plans_dir / "sweep"
        plan_dir.mkdir(parents=True)
        plan_yml = {
            "name": "sweep",
            "intent": "Sweep the contradiction",
            "waves": [
                {"id": 1, "depends_on": [],
                 "tasks": ["1.1_no-control", "1.2_models", "1.3_routes"]},
            ],
        }
        (plan_dir / "plan.yml").write_text(yaml.dump(plan_yml))
        (plan_dir / "status.json").write_text(json.dumps({
            "tasks": {
                "1.1_no-control": {"status": "blocked"},
                "1.2_models": {"status": "completed"},
                "1.3_routes": {"status": "completed"},
            }
        }))

        plan_job_dir = jobs_dir / "j_plan_sweep"
        plan_job_dir.mkdir(parents=True)
        (plan_job_dir / "task.json").write_text(json.dumps({"plan_name": "sweep"}))
        (plan_job_dir / "state.json").write_text(json.dumps({"status": "running", "job_type": "plan"}))
        (plan_job_dir / "stdout.log").write_text("")

        children = [
            ("j_blocked01", "1.1_no-control", "blocked"),
            ("j_models02", "1.2_models", "completed"),
            ("j_routes03", "1.3_routes", "completed"),
        ]
        for cid, ref, status in children:
            cdir = jobs_dir / cid
            cdir.mkdir(parents=True)
            (cdir / "task.json").write_text(json.dumps({
                "task_id": ref, "parent_job": "j_plan_sweep",
            }))
            (cdir / "state.json").write_text(json.dumps({
                "status": status, "duration_seconds": 3.0, "created_at": 1000,
            }))

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            args = SimpleNamespace(composite_id="j_plan_sweep", watch=False)
            res = logs_command(args)

            assert res == 0
            out = capsys.readouterr().out
            assert "snodo logs j_blocked01" in out
            assert "snodo logs <child_job_id>" not in out
            # A wave with six tasks or one stays readable: only the row that
            # needs a look earns a hint; healthy children do not.
            assert "snodo logs j_models02" not in out
            assert "snodo logs j_routes03" not in out


def test_plan_job_watch_hint_points_at_the_command_that_follows(capsys):
    """Following a plan is one command that already exists; the non-watch view
    points at it rather than offering a second way to watch."""
    import json
    import yaml

    with tempfile.TemporaryDirectory() as tmp_dir:
        snodo_dir = Path(tmp_dir) / ".snodo"
        jobs_dir = snodo_dir / "jobs"
        plans_dir = snodo_dir / "plans"

        plan_dir = plans_dir / "sweep"
        plan_dir.mkdir(parents=True)
        (plan_dir / "plan.yml").write_text(yaml.dump({
            "name": "sweep", "intent": "Sweep",
            "waves": [{"id": 1, "depends_on": [], "tasks": ["1.1_x"]}],
        }))
        (plan_dir / "status.json").write_text(json.dumps({
            "tasks": {"1.1_x": {"status": "completed"}}
        }))

        plan_job_dir = jobs_dir / "j_plan_w"
        plan_job_dir.mkdir(parents=True)
        (plan_job_dir / "task.json").write_text(json.dumps({"plan_name": "sweep"}))
        (plan_job_dir / "state.json").write_text(json.dumps({"status": "completed", "job_type": "plan"}))
        (plan_job_dir / "stdout.log").write_text("")

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            args = SimpleNamespace(composite_id="j_plan_w", watch=False)
            res = logs_command(args)

            assert res == 0
            out = capsys.readouterr().out
            assert "Follow this plan live: snodo logs j_plan_w --watch" in out


def test_plan_job_with_children_still_surfaces_them(capsys):
    """A plan that spawns a child task job per task keeps the #279 behaviour:
    the non-watch view names the children and does not print a summary only."""
    import json
    import yaml

    with tempfile.TemporaryDirectory() as tmp_dir:
        snodo_dir = Path(tmp_dir) / ".snodo"
        jobs_dir = snodo_dir / "jobs"
        plans_dir = snodo_dir / "plans"

        plan_dir = plans_dir / "spawns"
        plan_dir.mkdir(parents=True)
        (plan_dir / "plan.yml").write_text(yaml.dump({
            "name": "spawns", "intent": "Spawn two",
            "waves": [{"id": 1, "depends_on": [], "tasks": ["1.1_a", "1.2_b"]}],
        }))
        (plan_dir / "status.json").write_text(json.dumps({
            "tasks": {"1.1_a": {"status": "completed"}, "1.2_b": {"status": "running"}}
        }))

        plan_job_dir = jobs_dir / "j_plan_spawns"
        plan_job_dir.mkdir(parents=True)
        (plan_job_dir / "task.json").write_text(json.dumps({"plan_name": "spawns"}))
        (plan_job_dir / "state.json").write_text(json.dumps({"status": "running", "job_type": "plan"}))
        # A child-spawning plan writes nothing to its own stdout.
        (plan_job_dir / "stdout.log").write_text("")

        children = [
            ("j_childa", "1.1_a", "completed"),
            ("j_childb", "1.2_b", "running"),
        ]
        for cid, ref, status in children:
            cdir = jobs_dir / cid
            cdir.mkdir(parents=True)
            (cdir / "task.json").write_text(json.dumps({
                "task_id": ref, "parent_job": "j_plan_spawns",
            }))
            (cdir / "state.json").write_text(json.dumps({
                "status": status, "duration_seconds": 4.0, "created_at": 1000,
            }))

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            args = SimpleNamespace(composite_id="j_plan_spawns", watch=False)
            res = logs_command(args)

            assert res == 0
            out = capsys.readouterr().out
            assert "Output is produced by child task jobs" in out
            assert "j_childa" in out
            assert "j_childb" in out
            # A running child earns a reachable hint with its real id (#279).
            assert "snodo logs j_childb" in out
            assert "(no stdout output)" not in out


def test_plan_job_with_own_output_streams_it(capsys):
    """A plan that ran its tasks in-process wrote the run to its own stdout.log;
    following it streams that output rather than printing only a summary."""
    import json
    import yaml

    with tempfile.TemporaryDirectory() as tmp_dir:
        snodo_dir = Path(tmp_dir) / ".snodo"
        jobs_dir = snodo_dir / "jobs"
        plans_dir = snodo_dir / "plans"

        plan_dir = plans_dir / "inproc"
        plan_dir.mkdir(parents=True)
        (plan_dir / "plan.yml").write_text(yaml.dump({
            "name": "inproc", "intent": "Run in-process",
            "waves": [{"id": 1, "depends_on": [], "tasks": ["1.1_solo"]}],
        }))
        (plan_dir / "status.json").write_text(json.dumps({
            "tasks": {"1.1_solo": {"status": "completed"}}
        }))

        plan_job_dir = jobs_dir / "j_plan_inproc"
        plan_job_dir.mkdir(parents=True)
        (plan_job_dir / "task.json").write_text(json.dumps({"plan_name": "inproc"}))
        (plan_job_dir / "state.json").write_text(json.dumps({"status": "completed", "job_type": "plan"}))
        # The whole run lives here — validator turns, tool calls, narration.
        (plan_job_dir / "stdout.log").write_text(
            "Wave 1:\n"
            "  [1.1_solo] executing...\n"
            "Turn 1: read_file\n"
            "Turn 2: (no tools called)\n"
            "  [1.1_solo] completed in 42.0s\n"
        )

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            args = SimpleNamespace(composite_id="j_plan_inproc", watch=False)
            res = logs_command(args)

            assert res == 0
            out = capsys.readouterr().out
            # The summary stays as framing...
            assert "Wave 1:" in out
            assert "1.1_solo" in out
            # ...and the run's own output is what the reader can actually see.
            assert "Turn 1: read_file" in out
            assert "Turn 2: (no tools called)" in out
            assert "  [1.1_solo] executing..." in out
            assert "(no stdout output)" not in out


def test_plan_job_with_own_output_watch_streams_it(capsys):
    """Following (--watch) an in-process plan run streams its stdout.log even
    though it has no child jobs, instead of stopping at the summary."""
    import json
    import yaml

    with tempfile.TemporaryDirectory() as tmp_dir:
        snodo_dir = Path(tmp_dir) / ".snodo"
        jobs_dir = snodo_dir / "jobs"
        plans_dir = snodo_dir / "plans"

        plan_dir = plans_dir / "inproc_w"
        plan_dir.mkdir(parents=True)
        (plan_dir / "plan.yml").write_text(yaml.dump({
            "name": "inproc_w", "intent": "Run in-process and follow",
            "waves": [{"id": 1, "depends_on": [], "tasks": ["1.1_solo"]}],
        }))
        (plan_dir / "status.json").write_text(json.dumps({
            "tasks": {"1.1_solo": {"status": "completed"}}
        }))

        plan_job_dir = jobs_dir / "j_plan_inproc_w"
        plan_job_dir.mkdir(parents=True)
        (plan_job_dir / "task.json").write_text(json.dumps({"plan_name": "inproc_w"}))
        (plan_job_dir / "state.json").write_text(json.dumps({"status": "completed", "job_type": "plan"}))
        (plan_job_dir / "stdout.log").write_text(
            "intent body\n"
            "Turn 32: (no tools called)\n"
        )

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            args = SimpleNamespace(composite_id="j_plan_inproc_w", watch=True)
            res = logs_command(args)

            assert res == 0
            out = capsys.readouterr().out
            assert "Following plan run j_plan_inproc_w" in out
            assert "Turn 32: (no tools called)" in out
            assert "Plan run j_plan_inproc_w finished (completed)" in out




def test_watch_stream_is_byte_identical_when_color_is_off(capsys, monkeypatch):
    """A piped / NO_COLOR watch prints exactly the log's bytes, in order (#294).

    The renderer must never alter what a non-interactive reader sees: every
    line the stdout.log holds is printed verbatim with its own newline. The
    capture stream here is not a tty, which is the real default for a pipe.
    """
    monkeypatch.delenv("NO_COLOR", raising=False)
    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_plain"
        job_dir.mkdir(parents=True)
        (job_dir / "stdout.log").write_text(
            "  Coder dispatched\n"
            "    [0:01] Turn 1: read_file(a.py)\n"
            "    [0:02] Turn 2: read_file(b.py)\n"
            "  Recovery stalled (attempt 2/3): halting loop\n"
        )

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            mock_manager = MagicMock()
            mock_manager._job_dir.return_value = job_dir
            mock_manager.get_status.return_value = {"status": "completed"}
            with patch("snodo.jobs.JobManager", return_value=mock_manager):
                args = SimpleNamespace(composite_id="j_plain", watch=True)
                assert logs_command(args) == 0

        out = capsys.readouterr().out
        assert out == (
            "  Coder dispatched\n"
            "    [0:01] Turn 1: read_file(a.py)\n"
            "    [0:02] Turn 2: read_file(b.py)\n"
            "  Recovery stalled (attempt 2/3): halting loop\n"
        )
        assert "\x1b" not in out


def test_watch_stream_is_byte_identical_under_no_color(capsys, monkeypatch):
    """NO_COLOR produces today's plain lines even when stdout looks like a tty."""
    monkeypatch.setenv("NO_COLOR", "1")
    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_nc"
        job_dir.mkdir(parents=True)
        (job_dir / "stdout.log").write_text(
            "    [0:01] Turn 1: read_file(a.py)\n"
            "    [0:02] Turn 2: read_file(b.py)\n"
        )

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            mock_manager = MagicMock()
            mock_manager._job_dir.return_value = job_dir
            mock_manager.get_status.return_value = {"status": "completed"}
            with patch("snodo.jobs.JobManager", return_value=mock_manager):
                args = SimpleNamespace(composite_id="j_nc", watch=True)
                assert logs_command(args) == 0

        out = capsys.readouterr().out
        assert out == (
            "    [0:01] Turn 1: read_file(a.py)\n"
            "    [0:02] Turn 2: read_file(b.py)\n"
        )
        assert "\x1b" not in out


def test_watch_stream_colors_and_compacts_when_color_is_on(capsys):
    """On an interactive terminal the watch styles lines and keeps a scrolling
    window of recent history rather than overwriting down to one row (#300):
    distinct turns and the halt that follows all stay visible together."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_color"
        job_dir.mkdir(parents=True)
        (job_dir / "stdout.log").write_text(
            "    [0:01] Turn 1: read_file(a.py)\n"
            "    [0:02] Turn 2: read_file(b.py)\n"
            "  Recovery stalled (attempt 2/3): halting loop\n"
        )

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            mock_manager = MagicMock()
            mock_manager._job_dir.return_value = job_dir
            mock_manager.get_status.return_value = {"status": "completed"}
            with patch("snodo.jobs.JobManager", return_value=mock_manager), \
                 patch("snodo.engine.progress.color_enabled", return_value=True):
                args = SimpleNamespace(composite_id="j_color", watch=True)
                assert logs_command(args) == 0

        out = capsys.readouterr().out
        assert "\x1b" in out
        stripped = _strip_ansi(out)
        # Neither turn overwrote the other, and the halt survived both.
        assert "Turn 1: read_file(a.py)" in stripped
        assert "Turn 2: read_file(b.py)" in stripped
        assert "Recovery stalled" in stripped


def _strip_ansi(text: str) -> str:
    import re
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)


def _plan_watch_tree(tmp_dir: str) -> None:
    """A plan run 'wave' with one task '1.1_a', running on disk.

    Only the files the watch reads directly — the plan dir, the plan job's
    stdout.log, the task-status file — are created here; the child job rows
    come from a patched JobManager so each test controls their statuses and
    durations without the process-reconcile that real running rows undergo.
    """
    import json
    import yaml

    snodo_dir = Path(tmp_dir) / ".snodo"
    plan_dir = snodo_dir / "plans" / "wave"
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text(yaml.dump({
        "name": "wave", "intent": "A long wave",
        "waves": [{"id": 1, "depends_on": [], "tasks": ["1.1_a"]}],
    }))
    (plan_dir / "status.json").write_text(json.dumps({
        "tasks": {"1.1_a": {"status": "running"}}
    }))

    plan_job_dir = snodo_dir / "jobs" / "j_plan_hb"
    plan_job_dir.mkdir(parents=True)
    (plan_job_dir / "task.json").write_text(json.dumps({"plan_name": "wave"}))
    (plan_job_dir / "state.json").write_text(json.dumps({"status": "running", "job_type": "plan"}))
    (plan_job_dir / "stdout.log").write_text("")


def _running_child_rows(duration: float) -> list[dict]:
    return [
        {
            "id": "j_plan_hb", "status": "running", "plan": "wave",
            "parent_job": "", "task_ref": "", "created_at": 900,
            "duration_seconds": None,
        },
        {
            "id": "j_child_hb", "status": "running", "plan": "",
            "parent_job": "j_plan_hb", "task_ref": "1.1_a",
            "created_at": 950, "duration_seconds": duration,
        },
    ]


def _install_fake_clock(monkeypatch, start: float = 1000.0, stop_after: int = 12):
    """Give logs_cmd a clock where one sleep advances time by exactly one second.

    Replaces the whole ``time`` module on the command's namespace, so only the
    watch is on fake time and the test's own timing stays real. Raises
    KeyboardInterrupt out of the loop after *stop_after* polls.
    """
    from snodo.cli.commands import logs_cmd

    clock = {"now": start, "polls": 0}

    def fake_sleep(_secs):
        clock["polls"] += 1
        clock["now"] += 1.0
        if clock["polls"] >= stop_after:
            raise KeyboardInterrupt

    monkeypatch.setattr(
        logs_cmd, "time",
        SimpleNamespace(time=lambda: clock["now"], sleep=fake_sleep),
    )
    return clock


def test_watch_updates_elapsed_with_no_status_change(capsys, monkeypatch):
    """A tty plan watch keeps the elapsed time of what is running current between
    transitions (#316) and a run of those heartbeats costs one row, repainted
    (#321): the numbers move but the waiting does not stack rows over the run.
    """
    clock = _install_fake_clock(monkeypatch)

    with tempfile.TemporaryDirectory() as tmp_dir:
        _plan_watch_tree(tmp_dir)
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            from snodo.jobs import JobManager

            def get_status(jid):
                return {
                    "status": "running",
                    "job_type": "plan",
                    "started_at": 900.0,
                    "task": {"plan_name": "wave"},
                }

            def list_jobs():
                # The child holds one status across every poll; only its
                # running time moves, exactly as a healthy coder's does.
                return _running_child_rows(round(clock["now"] - 950.0, 1))

            with patch.object(JobManager, "get_status", side_effect=get_status), \
                 patch.object(JobManager, "list_jobs", side_effect=list_jobs), \
                 patch("snodo.engine.progress.color_enabled", return_value=True):
                args = SimpleNamespace(composite_id="j_plan_hb", watch=True)
                assert logs_command(args) == 0

    out = capsys.readouterr().out
    # The liveness line: drawn in place (a cursor move is present), naming
    # the elapsed time of the run and of what is still running.
    assert "\x1b[K" in out, out
    heartbeats = [ln for ln in _strip_ansi(out).splitlines() if "no status change" in ln]
    assert len(heartbeats) >= 2, heartbeats
    # It keeps the elapsed time *current*: plan 1:45 at the first draw grew to
    # 1:50 at the next, and the child crossed from seconds into minutes.
    assert any("plan 1:45" in ln for ln in heartbeats), heartbeats
    assert any("plan 1:50" in ln for ln in heartbeats), heartbeats
    assert any("1:00" in ln for ln in heartbeats), heartbeats
    # One row for the run, not one row each (#321): the second heartbeat was
    # painted by moving the cursor back up onto the row the first claimed, so
    # the two draws share a row even though their texts differ.
    assert out.count("no status change") == 2, out
    assert "\x1b[1A" in out, out
    # Alive without being a busy repaint: the status block is not reprinted,
    # only the one heartbeat line moves.
    assert out.count("Following plan run j_plan_hb") == 2
    assert "Intent: A long wave" in _strip_ansi(out)


def test_plan_watch_prints_quiet_own_log_line_once(capsys, monkeypatch):
    """Heartbeats must not repaint a committed plan log line on each poll."""
    clock = _install_fake_clock(monkeypatch, stop_after=12)

    with tempfile.TemporaryDirectory() as tmp_dir:
        _plan_watch_tree(tmp_dir)
        log_path = Path(tmp_dir) / ".snodo" / "jobs" / "j_plan_hb" / "stdout.log"
        log_path.write_text("Plan: provider-comes-from-the-declaration\nIntent: A long wave\n")

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            from snodo.jobs import JobManager

            def get_status(_jid):
                return {
                    "status": "running", "job_type": "plan", "started_at": 900.0,
                    "task": {"plan_name": "wave"},
                }

            def list_jobs():
                return _running_child_rows(round(clock["now"] - 950.0, 1))

            with patch.object(JobManager, "get_status", side_effect=get_status), \
                 patch.object(JobManager, "list_jobs", side_effect=list_jobs), \
                 patch("snodo.engine.progress.color_enabled", return_value=True):
                assert logs_command(SimpleNamespace(
                    composite_id="j_plan_hb", watch=True,
                )) == 0

    out = capsys.readouterr().out
    assert out.count("Plan: provider-comes-from-the-declaration") == 1, out
    assert out.count("Intent: A long wave") == 1, out
    assert out.count("no status change") >= 2, out


def test_watch_appends_current_tree_when_task_completes(capsys, monkeypatch):
    """A completion gets a new interactive tree instead of leaving the opening snapshot live."""
    _install_fake_clock(monkeypatch, stop_after=7)
    polls = {"n": 0}

    with tempfile.TemporaryDirectory() as tmp_dir:
        _plan_watch_tree(tmp_dir)
        status_path = Path(tmp_dir) / ".snodo" / "plans" / "wave" / "status.json"
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            from snodo.jobs import JobManager

            def get_status(jid):
                return {
                    "status": "running",
                    "job_type": "plan",
                    "started_at": 900.0,
                    "task": {"plan_name": "wave"},
                }

            def list_jobs():
                polls["n"] += 1
                rows = _running_child_rows(7.5)
                if polls["n"] >= 2:
                    rows[1]["status"] = "completed"
                    rows[1]["duration_seconds"] = 8.0
                    status_path.write_text('{"tasks": {"1.1_a": {"status": "completed"}}}')
                return rows

            with patch.object(JobManager, "get_status", side_effect=get_status), \
                 patch.object(JobManager, "list_jobs", side_effect=list_jobs), \
                 patch("snodo.engine.progress.color_enabled", return_value=True):
                args = SimpleNamespace(composite_id="j_plan_hb", watch=True)
                assert logs_command(args) == 0

    out = _strip_ansi(capsys.readouterr().out)
    assert out.count("1.1_a: running") == 1
    assert "1.1_a: completed" in out
    current_tree = out.rsplit("Progress: 1/1 completed", 1)[-1]
    assert "1.1_a: running" not in current_tree


def test_watch_event_between_heartbeats_keeps_its_row(capsys, monkeypatch):
    """A real turn arriving between heartbeats ends the first run of waiting
    (#321): the turn keeps its own row and the next heartbeat paints a fresh
    one under it — the history of real events is never repainted over.
    """
    clock = _install_fake_clock(monkeypatch)

    with tempfile.TemporaryDirectory() as tmp_dir:
        _plan_watch_tree(tmp_dir)
        turn_line = "    [0:28] Turn 5: read_file(src/app.tsx)\n"
        plan_job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_plan_hb"
        (plan_job_dir / "stdout.log").write_text(turn_line)
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            from snodo.jobs import JobManager

            def get_status(jid):
                return {
                    "status": "running",
                    "job_type": "plan",
                    "started_at": 900.0,
                    "task": {"plan_name": "wave"},
                }

            def list_jobs():
                return _running_child_rows(round(clock["now"] - 950.0, 1))

            with patch.object(JobManager, "get_status", side_effect=get_status), \
                 patch.object(JobManager, "list_jobs", side_effect=list_jobs), \
                 patch("snodo.engine.progress.color_enabled", return_value=True):
                args = SimpleNamespace(composite_id="j_plan_hb", watch=True)
                assert logs_command(args) == 0

    out = capsys.readouterr().out
    # Two heartbeat draws; the committed turn stays visible above the live
    # heartbeat row without being included in each heartbeat repaint.
    assert out.count("no status change") == 2, out
    assert "\x1b[1A" in out, out
    assert out.count("Turn 5: read_file(src/app.tsx)") == 1, out


def test_watch_non_tty_never_repaints(capsys, monkeypatch):
    """A piped / redirected plan watch stays today's plain append-only lines
    (#316): no cursor movement, no repeated blocks, nothing to flood the pipe.
    """
    clock = _install_fake_clock(monkeypatch)

    with tempfile.TemporaryDirectory() as tmp_dir:
        _plan_watch_tree(tmp_dir)
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            from snodo.jobs import JobManager

            def get_status(jid):
                return {
                    "status": "running",
                    "job_type": "plan",
                    "started_at": 900.0,
                    "task": {"plan_name": "wave"},
                }

            def list_jobs():
                return _running_child_rows(round(clock["now"] - 950.0, 1))

            # No colour patch at all: a non-tty stdout yields renderer None,
            # which is the real condition behind a pipe or a redirect.
            with patch.object(JobManager, "get_status", side_effect=get_status), \
                 patch.object(JobManager, "list_jobs", side_effect=list_jobs):
                args = SimpleNamespace(composite_id="j_plan_hb", watch=True)
                assert logs_command(args) == 0

    out = capsys.readouterr().out
    assert "\x1b" not in out, out
    assert "no status change" not in out, out
    # Exactly what it emits today: the opening snapshot, and nothing further
    # while no status changes.
    assert out.count("Following plan run j_plan_hb") == 2
    assert out.count("1.1_a") == 1
    assert "1.1_a: running" in out


def test_watch_duration_crosses_units(capsys, monkeypatch):
    """A duration shown by the watch reads in its larger unit as it grows (#316):
    1355.5 seconds is "22:35", and one under a minute still reads as seconds.
    """
    _install_fake_clock(monkeypatch, stop_after=2)
    polls = {"n": 0}

    with tempfile.TemporaryDirectory() as tmp_dir:
        _plan_watch_tree(tmp_dir)
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            from snodo.jobs import JobManager

            def get_status(jid):
                if polls["n"] >= 1:
                    return {
                        "status": "completed", "exit_code": 0,
                        "job_type": "plan", "task": {"plan_name": "wave"},
                    }
                return {
                    "status": "running", "job_type": "plan",
                    "task": {"plan_name": "wave"},
                }

            def list_jobs():
                rows = _running_child_rows(7.5)
                if polls["n"] >= 1:
                    # The child lands with 22m35s of work.
                    rows[1]["status"] = "completed"
                    rows[1]["duration_seconds"] = 1355.5
                polls["n"] += 1
                return rows

            with patch.object(JobManager, "get_status", side_effect=get_status), \
                 patch.object(JobManager, "list_jobs", side_effect=list_jobs):
                args = SimpleNamespace(composite_id="j_plan_hb", watch=True)
                assert logs_command(args) == 0

    out = capsys.readouterr().out
    # Minutes once past a minute, still plain seconds under one.
    assert "in 22:35" in out, out
    assert "in 7.5s" in out, out
    assert "1355.5s" not in out, out


def _write_recon(root, status="running", results=None):
    import json
    recon = Path(root) / ".snodo" / "recons" / "rec_test"
    recon.mkdir(parents=True, exist_ok=True)
    (recon / "state.json").write_text(json.dumps({
        "query": "test query", "status": status, "agents": ["agent"],
    }))
    if results is not None:
        (recon / "results.json").write_text(json.dumps(results))
    return recon


def test_recon_watch_follows_and_prints_each_position_once(capsys, monkeypatch):
    import json
    from snodo.cli.commands import logs_cmd

    with tempfile.TemporaryDirectory() as root:
        recon = _write_recon(root)
        calls = {"count": 0}

        def poll(_seconds):
            calls["count"] += 1
            result = {"agent": "same", "model": "m", "result": "answer"}
            (recon / "results.json").write_text(json.dumps([result, result]))
            (recon / "state.json").write_text(json.dumps({"status": "complete"}))

        monkeypatch.setattr(logs_cmd.time, "sleep", poll)
        with patch("snodo.infrastructure.paths.require_project_root", return_value=root):
            assert logs_command(SimpleNamespace(composite_id="rec_test", watch=True)) == 0
    out = capsys.readouterr().out
    assert out.count("--- same (m) ---") == 2
    assert out.count("answer") == 2
    assert out.count("Recon: rec_test") == 1
    assert calls["count"] == 1


def test_recon_watch_finished_and_failed_print_results_once(capsys):
    import json

    for status in ("complete", "failed"):
        with tempfile.TemporaryDirectory() as root:
            recon = _write_recon(root, status, [{"agent": "a", "model": "m", "result": status}])
            with patch("snodo.infrastructure.paths.require_project_root", return_value=root):
                assert logs_command(SimpleNamespace(composite_id="rec_test", watch=True)) == 0
            assert capsys.readouterr().out.count(status) >= 1
            assert json.loads((recon / "results.json").read_text())[0]["result"] == status


def test_recon_watch_interrupt_is_quiet_and_returns_130(capsys, monkeypatch):
    from snodo.cli.commands import logs_cmd
    with tempfile.TemporaryDirectory() as root:
        _write_recon(root)
        def interrupt(_seconds):
            raise KeyboardInterrupt
        monkeypatch.setattr(logs_cmd.time, "sleep", interrupt)
        with patch("snodo.infrastructure.paths.require_project_root", return_value=root):
            assert logs_command(SimpleNamespace(composite_id="rec_test", watch=True)) == 130
    assert "keeps running" not in capsys.readouterr().out


def test_recon_non_watch_output_unchanged(capsys):
    with tempfile.TemporaryDirectory() as root:
        _write_recon(root, "complete", [{"agent": "a", "model": "m", "result": "answer"}])
        with patch("snodo.infrastructure.paths.require_project_root", return_value=root):
            assert logs_command(SimpleNamespace(composite_id="rec_test", watch=False)) == 0
    assert capsys.readouterr().out == (
        "Recon: rec_test\nQuery: test query\nStatus: complete\nAgents: agent\n\n"
        "--- a (m) ---\nanswer\n\n"
    )


def test_recon_watch_interleaves_events_and_results_and_drains(capsys, monkeypatch):
    import json
    from snodo.cli.commands import logs_cmd

    with tempfile.TemporaryDirectory() as tmp_dir:
        recon_dir = Path(tmp_dir) / ".snodo" / "recons" / "rec_watch"
        recon_dir.mkdir(parents=True)
        state = recon_dir / "state.json"
        results = recon_dir / "results.json"
        events = recon_dir / "events.jsonl"
        state.write_text('{"status":"running","query":"q"}')
        results.write_text("[]")
        events.write_text('{"timestamp":"t1","lane":1,"agent":"A","model":"same","kind":"start","detail":{}}\n')
        polls = iter([
            ('{"timestamp":"t2","lane":2,"agent":"B","model":"same","kind":"tool_turn","detail":{"tools":["search"]}}',
             [{"agent": "A", "model": "same", "result": "answer A"}], False),
            ('{"timestamp":"t3","lane":1,"agent":"A","model":"same","kind":"finish","detail":{}}',
             [{"agent": "A", "model": "same", "result": "answer A"}, {"agent": "B", "model": "same", "result": "answer B"}], True),
        ])

        def sleep(_):
            event, rows, done = next(polls)
            with events.open("a") as f:
                f.write(event + "\n")
            results.write_text(json.dumps(rows))
            if done:
                state.write_text('{"status":"complete","query":"q"}')

        monkeypatch.setattr(logs_cmd.time, "sleep", sleep)
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            assert logs_command(SimpleNamespace(composite_id="rec_watch", watch=True)) == 0

    out = capsys.readouterr().out
    assert out.index("lane 2 B") < out.index("--- A")
    assert out.index("lane 1 A") < out.index("--- B")
    assert out.count("answer A") == 1
    assert out.count("answer B") == 1
    assert out.index("lane 1 A") < out.index("--- B")


def test_recon_watch_preserves_partial_event_until_next_poll(capsys, monkeypatch):
    import json
    from snodo.cli.commands import logs_cmd

    with tempfile.TemporaryDirectory() as tmp_dir:
        d = Path(tmp_dir) / ".snodo" / "recons" / "rec_partial"
        d.mkdir(parents=True)
        (d / "state.json").write_text('{"status":"running"}')
        (d / "results.json").write_text("[]")
        event_path = d / "events.jsonl"
        event = json.dumps({"timestamp": "t", "lane": 3, "agent": "C", "model": "m", "kind": "start", "detail": {}})
        event_path.write_text(event[:20])
        calls = iter([False, True])

        def sleep(_):
            if next(calls):
                with event_path.open("a") as f:
                    f.write(event[20:] + "\n")
                (d / "state.json").write_text('{"status":"complete"}')

        monkeypatch.setattr(logs_cmd.time, "sleep", sleep)
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            assert logs_command(SimpleNamespace(composite_id="rec_partial", watch=True)) == 0
    assert capsys.readouterr().out.count("lane 3 C") == 1


def test_recon_watch_without_events_file_and_nonwatch_output_unchanged(capsys, monkeypatch):
    from snodo.cli.commands import logs_cmd

    with tempfile.TemporaryDirectory() as tmp_dir:
        d = Path(tmp_dir) / ".snodo" / "recons" / "rec_old"
        d.mkdir(parents=True)
        (d / "state.json").write_text('{"status":"running","query":"q"}')
        (d / "results.json").write_text("[]")
        monkeypatch.setattr(logs_cmd.time, "sleep", lambda _: (d / "state.json").write_text('{"status":"complete","query":"q"}'))
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            assert logs_command(SimpleNamespace(composite_id="rec_old", watch=True)) == 0
            watched = capsys.readouterr().out
            assert "No results yet." not in watched
            assert logs_command(SimpleNamespace(composite_id="rec_old", watch=False)) == 0
    assert capsys.readouterr().out == "Recon: rec_old\nQuery: q\nStatus: complete\n\nNo results yet.\n"


def test_recon_usage_summary_includes_failed_agent_as_unknown(capsys):
    from snodo.cli.commands.logs_cmd import _print_recon_usage

    _print_recon_usage([
        {"agent": "a", "model": "model-a", "usage": [{"input_tokens": 10, "output_tokens": 4, "duration_ms": 1000}]},
        {"agent": "b", "model": "model-b", "usage": [{"input_tokens": 20, "output_tokens": 6, "duration_ms": 2000}]},
        {"agent": "c", "model": "model-c", "error": "failed", "usage": []},
    ], {"created_at": 10, "completed_at": 19})
    output = capsys.readouterr().out
    assert "model-a: 10 | 4 | 1.0s | 4.0 C" in output
    assert "model-b: 20 | 6 | 2.0s | 3.0 C" in output
    assert "model-c: n/a | n/a | — | n/a" in output
    assert "total: 30 | 10 | 9.0s |" in output


def test_recon_usage_summary_with_no_usage_is_not_zero(capsys):
    from snodo.cli.commands.logs_cmd import _print_recon_usage

    _print_recon_usage([], {"created_at": 2, "completed_at": 7})
    assert capsys.readouterr().out.splitlines() == [
        "Usage: role | input tokens | output tokens | model time / wall time | output tok/s",
        "total: n/a | n/a | 5.0s | n/a",
    ]


def test_recon_usage_summary_skips_malformed_records_and_shows_unknown_values(capsys):
    from snodo.cli.commands.logs_cmd import _print_recon_usage

    _print_recon_usage([
        None,
        {"model": "model-a", "usage": [None, "corrupt", {
            "input_tokens": 8, "output_tokens": 3, "duration_ms": 1000,
        }]},
        {"usage": []},
    ], {})

    output = capsys.readouterr().out
    assert "model-a: 8 | 3 | 1.0s | 3.0 C" in output
    assert "unknown: n/a | n/a | — | n/a" in output
    assert "total: 8 | 3 | 1.0s |" in output


def test_plan_watch_prints_before_child_job_lookup(capsys):
    """The watch announces itself before a potentially slow child scan."""
    import json

    with tempfile.TemporaryDirectory() as tmp_dir:
        job_dir = Path(tmp_dir) / ".snodo" / "jobs" / "j_plan_early"
        job_dir.mkdir(parents=True)
        (job_dir / "task.json").write_text(json.dumps({"plan_name": "early"}))
        (job_dir / "state.json").write_text(json.dumps({"status": "completed", "job_type": "plan"}))
        (job_dir / "stdout.log").write_text("")
        (Path(tmp_dir) / ".snodo" / "plans" / "early").mkdir(parents=True)
        seen = []

        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            def slow_children(*args, **kwargs):
                seen.append(capsys.readouterr().out.splitlines()[0])
                return None, {}

            with patch("snodo.jobs.index_plan_jobs", side_effect=slow_children), \
                 patch("snodo.jobs.JobManager.get_status", return_value={
                     "status": "completed", "job_type": "plan", "task": {"plan_name": "early"},
                 }):
                assert logs_command(SimpleNamespace(composite_id="j_plan_early", watch=True)) == 0

        assert seen == ["Following plan run j_plan_early ..."]


def test_watch_refreshes_child_lookup_when_plan_status_changes(capsys, monkeypatch):
    """A status-file change refreshes child rows before the interval expires."""
    from snodo.cli.commands import logs_cmd as logs_module

    clock = {"now": 1000.0, "polls": 0}
    with tempfile.TemporaryDirectory() as tmp_dir:
        _plan_watch_tree(tmp_dir)
        status_path = Path(tmp_dir) / ".snodo" / "plans" / "wave" / "status.json"

        def fake_sleep(_secs):
            clock["polls"] += 1
            clock["now"] += 1.0
            if clock["polls"] == 1:
                status_path.write_text('{"tasks":{"1.1_a":{"status":"blocked"}}}')
            if clock["polls"] >= 3:
                raise KeyboardInterrupt

        monkeypatch.setattr(logs_module, "time", SimpleNamespace(
            time=lambda: clock["now"], sleep=fake_sleep,
        ))
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            from snodo.jobs import JobManager

            lookups = {"count": 0}

            def get_status(_jid):
                return {"status": "running", "job_type": "plan", "started_at": 900.0,
                        "task": {"plan_name": "wave"}}

            def list_jobs():
                lookups["count"] += 1
                state = "blocked" if clock["polls"] == 1 else "running"
                return [{"id": "j_child_hb", "status": state, "task_ref": "1.1_a",
                         "created_at": 950, "duration_seconds": 50}]

            with patch.object(JobManager, "get_status", side_effect=get_status), \
                 patch.object(JobManager, "list_jobs", side_effect=list_jobs), \
                 patch("snodo.engine.progress.color_enabled", return_value=False):
                assert logs_command(SimpleNamespace(composite_id="j_plan_hb", watch=True)) == 0

    assert lookups["count"] == 2  # initial snapshot plus immediate status-change refresh
    out = capsys.readouterr().out
    assert "[1.1_a] blocked (job j_child_hb)" in out or "[1.1_a] blocked\n" in out


def test_watch_reuses_child_lookup_between_unchanged_polls(capsys, monkeypatch):
    """A quiet watch refreshes child rows less often than its one-second poll."""
    clock = _install_fake_clock(monkeypatch, stop_after=12)

    with tempfile.TemporaryDirectory() as tmp_dir:
        _plan_watch_tree(tmp_dir)
        with patch("snodo.infrastructure.paths.require_project_root", return_value=tmp_dir):
            from snodo.jobs import JobManager

            lookups = {"count": 0}

            def get_status(_jid):
                return {
                    "status": "running", "job_type": "plan", "started_at": 900.0,
                    "task": {"plan_name": "wave"},
                }

            def list_jobs():
                lookups["count"] += 1
                return _running_child_rows(round(clock["now"] - 950.0, 1))

            with patch.object(JobManager, "get_status", side_effect=get_status), \
                 patch.object(JobManager, "list_jobs", side_effect=list_jobs), \
                 patch("snodo.engine.progress.color_enabled", return_value=True):
                assert logs_command(SimpleNamespace(
                    composite_id="j_plan_hb", watch=True,
                )) == 0

    out = capsys.readouterr().out
    assert lookups["count"] == 6  # initial snapshot plus every second poll
    heartbeats = [line for line in _strip_ansi(out).splitlines() if "no status change" in line]
    assert any("plan 1:45" in line for line in heartbeats), heartbeats
    assert any("plan 1:50" in line for line in heartbeats), heartbeats
