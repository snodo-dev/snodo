"""Regression coverage for plan logs startup with a large job history."""

import json
import os
import selectors
import subprocess
import sys
import time
from pathlib import Path


def test_plan_logs_first_output_does_not_scan_or_rewrite_job_history(tmp_path):
    snodo_dir = tmp_path / ".snodo"
    jobs_dir = snodo_dir / "jobs"
    plan_dir = snodo_dir / "plans" / "many-jobs"
    plan_dir.mkdir(parents=True)

    (plan_dir / "plan.yml").write_text(
        "name: many-jobs\nintent: Startup regression\nwaves:\n"
        "  - id: 1\n    depends_on: []\n    tasks: [1.1_task]\n"
    )
    (plan_dir / "status.json").write_text('{"tasks":{"1.1_task":{"status":"running"}}}')

    plan_job = jobs_dir / "j_plan_many"
    plan_job.mkdir(parents=True)
    (plan_job / "task.json").write_text('{"plan_name":"many-jobs"}')
    (plan_job / "state.json").write_text('{"status":"running","job_type":"plan"}')
    (plan_job / "stdout.log").write_text("")

    child = jobs_dir / "j_child_many"
    child.mkdir()
    (child / "task.json").write_text(
        '{"task_id":"1.1_task","parent_job":"j_plan_many"}'
    )
    (child / "state.json").write_text('{"status":"running"}')

    unrelated_states = []
    for index in range(800):
        job_dir = jobs_dir / f"j_history_{index:04d}"
        job_dir.mkdir()
        state = job_dir / "state.json"
        # Include stale-running records to cover reconciliation's worst case.
        state.write_text(json.dumps({
            "status": "running" if index % 20 == 0 else "completed",
            "job_type": "task",
            "created_at": index,
        }))
        unrelated_states.append((state, state.read_bytes()))

    env = os.environ.copy()
    repo_root = str(Path(__file__).resolve().parents[2])
    env["PYTHONPATH"] = repo_root + os.pathsep + env.get("PYTHONPATH", "")
    process = subprocess.Popen(
        [sys.executable, "-m", "snodo", "logs", "j_plan_many"],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    try:
        assert process.stdout is not None
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            started = time.monotonic()
            assert selector.select(timeout=30), "snodo logs produced no first output within 30 seconds"
            first_line = process.stdout.readline()
            elapsed = time.monotonic() - started
        assert first_line.strip(), "snodo logs emitted an empty first line"
        assert elapsed < 30
    finally:
        process.kill()
        process.wait(timeout=5)

    changed = [str(path) for path, original in unrelated_states if path.read_bytes() != original]
    assert not changed, f"snodo logs rewrote unrelated job states: {changed[:5]}"
