"""The model recorded in a worker job reaches the takeover decision."""
import json
from types import SimpleNamespace

import pytest

from snodo.cli.commands import run_cmd
from snodo.core.interfaces import Task
from snodo.engine.nodes.coder_takeover import execute_with_takeover
from snodo.coders.base import LLMCallError
from tests.engine.test_coder_takeover import setup, exhausted


@pytest.mark.parametrize("source,mode_pin,benchmark,expected", [
    ("default", False, False, False),
    ("jev", False, False, False),
    ("cli", False, False, True),
    ("pinned", True, False, True),
    (None, False, False, False),
    ("default", False, True, True),
])
def test_stored_worker_job_reaches_takeover_decision(monkeypatch, tmp_path, source, mode_pin, benchmark, expected):
    job_dir = tmp_path / ".snodo" / "jobs" / "j_test"
    job_dir.mkdir(parents=True)
    stored = {"model": "first", "benchmark": benchmark}
    if source is not None:
        stored["model_source"] = source
    (job_dir / "task.json").write_text(json.dumps(stored))
    monkeypatch.setenv("SNODO_JOB_ID", "j_test")
    monkeypatch.delenv("SNODO_PLAN_JOB", raising=False)
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(tmp_path))
    monkeypatch.setattr(run_cmd, "_record_task_start", lambda *a: None)
    monkeypatch.setattr(run_cmd, "_resolve_session", lambda *a: (None, "producer"))
    monkeypatch.setattr(run_cmd, "_setup_memory", lambda *a: (None, None, None))
    monkeypatch.setattr(run_cmd, "setup_attempt", lambda *a, **k: None)
    monkeypatch.setattr(run_cmd, "attempt_workspace_facts", lambda *a: (None, "task"))
    monkeypatch.setattr(run_cmd, "fail_graph_start", lambda *a, **k: 1)
    mode = SimpleNamespace(coder_config={"model": "first"} if mode_pin else {})
    protocol = SimpleNamespace(initial_mode="producer", get_mode=lambda name: mode)
    decisions = []

    def build(args, *a, **kw):
        builder, state, calls, _, _ = setup(monkeypatch, tmp_path, {"first": exhausted(), "second": "done"})
        builder.protocol = protocol
        builder.coder_model_source = args.model_source
        if expected:
            with pytest.raises(LLMCallError):
                execute_with_takeover(builder, state)
        else:
            assert execute_with_takeover(builder, state) == ["done"]
        decisions.append(len(calls) == 1)
        return None

    monkeypatch.setattr(run_cmd, "_build_graph", build)
    args = run_cmd.RunArgs(model="first", no_isolation=True)
    assert run_cmd._execute_task(args, protocol, Task(id="task", spec="work"), "first") == 1
    assert decisions == [expected]
