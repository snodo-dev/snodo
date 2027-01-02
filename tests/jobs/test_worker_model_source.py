"""Model provenance survives job storage and background submission."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from snodo.cli.commands.background_job import _submit_background_job
from snodo.jobs.runner import build_command


@pytest.mark.parametrize("model,source", [(None, "default"), ("named", "cli")])
def test_background_records_source(monkeypatch, tmp_path, model, source):
    protocol = tmp_path / "protocol.yml"
    protocol.write_text("name: test")
    manager = MagicMock()
    manager.submit.return_value = "j_test"
    monkeypatch.setattr("snodo.jobs.JobManager", lambda root: manager)
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(tmp_path))
    monkeypatch.setattr("snodo.config.ConfigManager.get_coder_model", lambda self: "default-model")
    args = SimpleNamespace(plan=None, description="work", protocol=str(protocol), model=model, mock=True)
    assert _submit_background_job(args) == 0
    task = manager.submit.call_args.args[0]
    assert task["model_source"] == source
    command = build_command("job", task)
    assert command[command.index("--model") + 1] == task["model"]


def test_benchmark_records_fixed_source(monkeypatch, tmp_path):
    import json
    from snodo.cli.commands import models_benchmark

    baseline = tmp_path / ".snodo" / "baselines" / "plan" / "task"
    baseline.mkdir(parents=True)
    (baseline / "baseline.json").write_text(json.dumps({
        "schema": "snodo.task-baseline.v1", "change_size": {"base_sha": "abc"},
    }))
    manager = MagicMock()
    manager.submit.return_value = "j_test"
    manager.wait_for.return_value = {"status": "completed"}
    monkeypatch.setattr(models_benchmark, "resolve_project_root", lambda: tmp_path)
    monkeypatch.setattr(models_benchmark, "_task_spec", lambda *a: "work")
    monkeypatch.setattr("snodo.cli.commands.models_benchmark_notice.print_benchmark_notice", lambda *a: None)
    monkeypatch.setattr("snodo.cli.commands.plan_compare.compare_models_command", lambda *a: 0)
    monkeypatch.setattr("snodo.jobs.JobManager", lambda root: manager)
    args = SimpleNamespace(plan="plan", task="task", model="named")
    assert models_benchmark.models_benchmark_run_command(args) == 0
    assert manager.submit.call_args.args[0]["model_source"] == "cli"


@pytest.mark.parametrize("pin,model,jev,expected", [
    (None, None, False, "default"),
    (None, None, True, "jev"),
    (None, "named", False, "cli"),
    ("fixed", None, False, "pinned"),
])
def test_wave_jobs_record_source(monkeypatch, tmp_path, pin, model, jev, expected):
    import json
    from snodo.cli.commands.plan_run import _run_plan
    from snodo.config import ConfigManager
    from snodo.infrastructure.config import CoderConfig, LlmConfig
    from snodo.jobs import JobManager
    from snodo.mcp.planner import PlannerMCP
    from tests.cli.test_plan_execution import (
        _create_multi_task_wave_plan, _make_plan_args, plan_project_env,
    )

    root = plan_project_env.__wrapped__(tmp_path, monkeypatch)
    config = {"model": pin} if pin else {}
    (root / ".snodo" / "protocol.yml").write_text(f'''
protocol_id: plan_model_p
name: Plan Model Protocol
version: "1.0.0"
initial_mode: producer
modes:
  - mode_id: producer
    name: Producer
    coder_config: {json.dumps(config)}
    tools: [edit]
    validators: [quality]
    concurrency: 2
validators:
  - validator_id: quality
    validator_type: quality
    criteria: [Pass quality]
disagreement_policy: unanimous
''')
    monkeypatch.setattr(ConfigManager, "get_coder_model", lambda self: "configured")
    monkeypatch.setattr("snodo.infrastructure.config.load_llm_config", lambda: LlmConfig(coder=CoderConfig(concurrency=2)))
    if jev:
        monkeypatch.setattr("snodo.cli.commands.plan_run.select_coder_model_with_source", lambda *a: ("selected", "jev"))
    jobs = []
    monkeypatch.setattr(JobManager, "submit", lambda self, child: jobs.append(child.copy()) or child["task_id"])
    monkeypatch.setattr(JobManager, "get_status", lambda self, job: {"status": "completed", "exit_code": 0})
    planner = PlannerMCP(root)
    plan, _, _ = _create_multi_task_wave_plan(planner, "source_test")
    assert _run_plan(_make_plan_args(plan, model=model, mock=not jev)) == 0
    assert len(jobs) == 2
    assert {job["model_source"] for job in jobs} == {expected}
