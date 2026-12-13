"""Plan-run model selection reaches sequential execution and concurrent jobs."""

import json

import pytest
from snodo.mcp.planner import PlannerMCP

from tests.cli.test_plan_execution import (
    _create_mock_plan,
    _create_multi_task_wave_plan,
    _make_plan_args,
    plan_project_env as _plan_project_env,
)


@pytest.fixture
def plan_project_env(tmp_path, monkeypatch):
    return _plan_project_env.__wrapped__(tmp_path, monkeypatch)


@pytest.mark.parametrize(
    ("pin", "cli_model", "expected"),
    [("protocol-pinned", None, "protocol-pinned"), ("protocol-pinned", "cli-model", "cli-model"), (None, None, "configured-model")],
)
def test_sequential_plan_dispatch_uses_resolved_model(
    plan_project_env, monkeypatch, pin, cli_model, expected
):
    from snodo.config import ConfigManager

    protocol = plan_project_env / ".snodo" / "protocol.yml"
    coder_config = {"model": pin} if pin else {}
    protocol.write_text(f'''
protocol_id: "plan_model_p"
name: "Plan Model Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    coder_config: {json.dumps(coder_config)}
    tools: ["edit"]
    validators: ["quality"]
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
''')
    monkeypatch.setattr(ConfigManager, "get_coder_model", lambda self: "configured-model")
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_mock_plan(planner, "model_selection_plan")
    args = _make_plan_args(plan_name, model=cli_model)
    seen = []
    monkeypatch.setattr("snodo.cli.commands.run_cmd._execute_task", lambda args, protocol, task, model: seen.append(model) or 0)
    assert __import__("snodo.cli.commands.plan_run", fromlist=["_run_plan"])._run_plan(args) == 0
    assert seen and set(seen) == {expected}


@pytest.mark.parametrize("pin,cli_model,expected", [("pinned-job-model", None, "pinned-job-model"), ("pinned-job-model", "cli-job-model", "cli-job-model"), (None, None, "configured-model")])
def test_concurrent_plan_child_jobs_use_resolved_model(
    plan_project_env, monkeypatch, pin, cli_model, expected
):
    from snodo.config import ConfigManager
    from snodo.infrastructure.config import CoderConfig, LlmConfig
    from snodo.jobs import JobManager

    coder_config = {"model": pin} if pin else {}
    (plan_project_env / ".snodo" / "protocol.yml").write_text(f'''
protocol_id: "plan_model_p"
name: "Plan Model Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    coder_config: {json.dumps(coder_config)}
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
''')
    monkeypatch.setattr(ConfigManager, "get_coder_model", lambda self: "configured-model")
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "parallel_model_selection")
    args = _make_plan_args(plan_name, model=cli_model)
    submitted = []
    monkeypatch.setattr(JobManager, "submit", lambda self, child: submitted.append(child) or child["task_id"])
    monkeypatch.setattr(JobManager, "get_status", lambda self, job: {"status": "completed", "exit_code": 0})
    monkeypatch.setattr("snodo.infrastructure.config.load_llm_config", lambda: LlmConfig(coder=CoderConfig(concurrency=2)))
    from snodo.cli.commands.plan_run import _run_plan
    assert _run_plan(args) == 0
    assert len(submitted) == 2
    assert {child["model"] for child in submitted} == {expected}


def test_concurrent_plan_tasks_select_model_and_coder_independently(
    plan_project_env, monkeypatch, capsys
):
    from snodo.config import ConfigManager
    from snodo.infrastructure.config import CoderConfig, LlmConfig
    from snodo.jobs import JobManager

    (plan_project_env / ".snodo" / "protocol.yml").write_text('''
protocol_id: "plan_model_p"
name: "Plan Model Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
''')
    monkeypatch.setattr(ConfigManager, "get_coder_model", lambda self: "configured-model")
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "parallel_model_selection")
    wave_dir = planner.plans_dir / plan_name / "wave_1"
    (wave_dir / "task_1_a_task.md").write_text("alpha specific work")
    (wave_dir / "task_1_b_task.md").write_text("beta specific work")
    args = _make_plan_args(plan_name, mock=False)
    submitted = []
    monkeypatch.setattr(JobManager, "submit", lambda self, child: submitted.append(child) or child["task_id"])
    monkeypatch.setattr(JobManager, "get_status", lambda self, job: {"status": "completed", "exit_code": 0})
    monkeypatch.setattr("snodo.infrastructure.config.load_llm_config", lambda: LlmConfig(coder=CoderConfig(concurrency=2)))

    def select(root, spec, config, default):
        if "alpha" in spec:
            return "opencode-cli/alpha", "jev"
        return "codex-cli/beta", "jev"

    monkeypatch.setattr("snodo.cli.commands.plan_run.select_coder_model_with_source", select)
    from snodo.cli.commands.plan_run import _run_plan
    assert _run_plan(args) == 0
    assert len(submitted) == 2
    expected = {"opencode-cli/alpha": "opencode-cli", "codex-cli/beta": "codex-cli"}
    assert {child["model"]: child["coder"] for child in submitted} == expected
    output = capsys.readouterr().out
    assert output.count("(source: jev)") == 2


def test_concurrent_plan_pins_bypass_task_selection(plan_project_env, monkeypatch):
    from snodo.config import ConfigManager
    from snodo.infrastructure.config import CoderConfig, LlmConfig
    from snodo.jobs import JobManager

    (plan_project_env / ".snodo" / "protocol.yml").write_text('''
protocol_id: "plan_model_p"
name: "Plan Model Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    coder_config: {model: "opencode-cli/pinned"}
    tools: ["edit"]
    validators: ["quality"]
    concurrency: 2
validators:
  - validator_id: "quality"
    validator_type: "quality"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
''')
    monkeypatch.setattr(ConfigManager, "get_coder_model", lambda self: "configured-model")
    monkeypatch.setattr("snodo.cli.commands.plan_run.select_coder_model_with_source", lambda *a: pytest.fail("selection should be bypassed"))
    planner = PlannerMCP(plan_project_env)
    plan_name, _, _ = _create_multi_task_wave_plan(planner, "parallel_model_selection")
    submitted = []
    monkeypatch.setattr(JobManager, "submit", lambda self, child: submitted.append(child) or child["task_id"])
    monkeypatch.setattr(JobManager, "get_status", lambda self, job: {"status": "completed", "exit_code": 0})
    monkeypatch.setattr("snodo.infrastructure.config.load_llm_config", lambda: LlmConfig(coder=CoderConfig(concurrency=2)))
    from snodo.cli.commands.plan_run import _run_plan
    assert _run_plan(_make_plan_args(plan_name)) == 0
    assert len(submitted) == 2
    assert {child["model"] for child in submitted} == {"opencode-cli/pinned"}
