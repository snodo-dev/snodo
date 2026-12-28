"""Tests for snodo models CLI command (models_cmd.py).

FILE: tests/cli/test_models_cmd.py
"""

import json
import subprocess

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import typer
from typer.testing import CliRunner

from snodo.cli.commands.models_cmd import (
    _apply_discrete_filters,
    _format_context,
    _get_models,
    _lookup_context,
    _lookup_price,
    _read_cache,
    _write_cache,
    models_check_command,
    models_command,
    models_set_baseline_command,
    register,
)
from snodo.cli.commands.models_benchmark import models_benchmark_run_command
from snodo.cli.commands.models_check import run_canary_call


@pytest.fixture
def mock_providers_config():
    """Mock ConfigManager providers."""
    class DummyProviderConfig:
        def __init__(self, api_key=None, api_key_env=None, base_url=None, models_endpoint=None, extra_headers=None):
            self.api_key = api_key
            self.api_key_env = api_key_env
            self.base_url = base_url
            self.models_endpoint = models_endpoint
            self.extra_headers = extra_headers

    return {
        "openai": DummyProviderConfig(api_key="sk-test-key"),
        "anthropic": DummyProviderConfig(api_key_env="ANTHROPIC_API_KEY"),
        "ollama": DummyProviderConfig(api_key="ollama-key", base_url="http://localhost:11434/v1"),
    }


# ============================================================================
# 1. Provider listing tests (_list_providers / models_command)
# ============================================================================

def test_models_command_list_providers_happy_path(mock_providers_config, monkeypatch, capsys):
    """models_command lists configured providers when keys are set."""
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: mock_providers_config)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")

    args = SimpleNamespace(provider=None, flush=False)
    res = models_command(args)

    assert res == 0
    out = capsys.readouterr().out
    assert "Configured providers:" in out
    assert "openai" in out
    assert "anthropic" in out


def test_snodo_cloud_login_enables_generic_model_discovery(monkeypatch, tmp_path, capsys):
    from snodo.config import ConfigManager, ProviderConfig

    cloud = ProviderConfig(base_url="https://gateway.example/v1", models_endpoint="https://gateway.example/v1/models")
    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {"snodo-cloud": cloud})
    monkeypatch.setattr(ConfigManager, "load", lambda self: {})
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: "cloud-secret")
    monkeypatch.setattr("snodo.cli.commands.models_cmd._CACHE_DIR", tmp_path / "models")
    monkeypatch.setattr("snodo.infrastructure.model_catalog.lookup", lambda name: {})
    response = MagicMock()
    response.json.return_value = {"data": [{"id": "@cf/vendor/model"}, {"id": "anthropic/claude"}]}
    response.raise_for_status = MagicMock()
    http = MagicMock()
    http.get.return_value = response
    monkeypatch.setitem(__import__("sys").modules, "httpx", http)

    assert "snodo-cloud" in __import__("snodo.cli.commands.models_cmd", fromlist=["_configured_provider_names"])._configured_provider_names({"snodo-cloud": cloud})
    assert models_command(SimpleNamespace(provider="snodo-cloud", flush=True)) == 0
    out = capsys.readouterr().out
    assert "snodo-cloud/@cf/vendor/model" in out
    assert "snodo-cloud/anthropic/claude" in out
    assert http.get.call_args.kwargs["headers"]["Authorization"] == "Bearer cloud-secret"


def test_snodo_cloud_without_login_is_listed_unavailable(monkeypatch, capsys):
    from snodo.config import ConfigManager, ProviderConfig

    cloud = ProviderConfig(models_endpoint="https://gateway.example/v1/models")
    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {"snodo-cloud": cloud})
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: None)
    assert models_command(SimpleNamespace(provider=None, flush=False)) == 0
    output = capsys.readouterr().out
    assert "snodo-cloud    unavailable" in output
    assert "snodo cloud login" in output


def _git(root, *args):
    subprocess.run(["git", *args], cwd=str(root), check=True, capture_output=True)


def test_set_baseline_stores_recorded_task_solution_and_replaces_it(tmp_path, monkeypatch):
    """The baseline uses the job's task commits, not the operator's HEAD."""
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "README.md").write_text("base\n")
    _git(root, "add", "README.md")
    _git(root, "commit", "-qm", "base")
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    _git(root, "checkout", "-qb", "task/demo/task-1-3")
    (root / "solution.txt").write_text("task solution\n")
    _git(root, "add", "solution.txt")
    _git(root, "commit", "-qm", "task solution")
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    _git(root, "checkout", "-q", "main")
    (root / ".snodo" / "plans" / "demo").mkdir(parents=True)
    job_dir = root / ".snodo" / "jobs" / "j_task"
    job_dir.mkdir(parents=True)
    (job_dir / "task.json").write_text(json.dumps({"task_id": "1.3", "task_plan": "demo"}))
    (job_dir / "state.json").write_text(json.dumps({
        "status": "completed",
        "cost": {
            "change_size": {
                "base_sha": base_sha, "head_sha": head_sha, "paths": ["solution.txt"],
                "files_changed": 1, "lines_added": 1, "lines_deleted": 0,
            },
            "provenance": {"model": "openai/task-model", "coder": "opencode-cli"},
        },
        "halt": {"validator_results": [{"validator_id": "tests", "passed": True}]},
    }))

    plan_dir = root / ".snodo" / "plans" / "demo"
    assert plan_dir.is_dir()
    monkeypatch.setattr("snodo.cli.commands.models_baseline.resolve_project_root", lambda: str(root))

    args = SimpleNamespace(set_baseline=True, plan="demo", task="1.3", json=False)
    assert models_set_baseline_command(args) == 0
    record_path = root / ".snodo" / "baselines" / "demo" / "1.3" / "baseline.json"
    diff_path = record_path.parent / "solution.diff"
    first = json.loads(record_path.read_text())
    assert first["model"] == "openai/task-model"
    assert first["coder"] == "opencode-cli"
    assert first["change_size"]["files_changed"] == 1
    assert first["change_size"]["base_sha"] == base_sha
    assert first["change_size"]["head_sha"] == head_sha
    assert "solution.txt" in diff_path.read_text()
    assert "task solution" in diff_path.read_text()
    assert "README.md" not in diff_path.read_text()

    assert models_set_baseline_command(args) == 0
    second = json.loads(record_path.read_text())
    assert second["diff_sha256"] == first["diff_sha256"]


def test_set_baseline_requires_completed_task(tmp_path, monkeypatch):
    plan_dir = tmp_path / ".snodo" / "plans" / "demo"
    plan_dir.mkdir(parents=True)
    task_dir = tmp_path / ".snodo" / "tasks" / "task-1"
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text('{"status": "blocked"}')
    monkeypatch.setattr("snodo.cli.commands.models_baseline.resolve_project_root", lambda: str(tmp_path))
    args = SimpleNamespace(set_baseline=True, plan="demo", task="task-1", json=False)
    assert models_set_baseline_command(args) == 1


def _write_inline_plan_job(root, plan, cost_paths):
    plan_dir = root / ".snodo" / "plans" / plan
    plan_dir.mkdir(parents=True)
    job_dir = root / ".snodo" / "jobs" / "j_plan"
    job_dir.mkdir(parents=True)
    (job_dir / "task.json").write_text(json.dumps({"plan_name": plan, "cwd": str(root), "wave": 1}))
    (job_dir / "state.json").write_text(json.dumps({
        "status": "completed",
        "completed_at": 2,
        "cost": {"change_size": {"paths": cost_paths}, "provenance": {"model": "inline/model", "coder": "test"}},
    }))


def _merge_inline_task(root, plan, task, filename, content):
    branch = f"task/{plan}/{task}/attempt"
    _git(root, "checkout", "-qb", branch)
    (root / filename).write_text(content)
    _git(root, "add", filename)
    _git(root, "commit", "-qm", f"{task} solution")
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "--no-ff", "-m", f"merge {task}", branch)
    merge_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    from snodo.infrastructure.audit import AuditLog
    AuditLog(str(root / ".snodo" / "audit.log")).append_event(
        "task_merged", {"op": "task_merged", "task_ref": task, "branch": branch, "merge_sha": merge_sha}
    )


def test_set_baseline_finds_single_inline_plan_task_in_real_git_history(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "README.md").write_text("base\n")
    _git(root, "add", "README.md")
    _git(root, "commit", "-qm", "base")
    _write_inline_plan_job(root, "inline", ["other.txt"])
    _merge_inline_task(root, "inline", "1.1", "one.txt", "one\n")
    monkeypatch.setattr("snodo.cli.commands.models_baseline.resolve_project_root", lambda: str(root))

    assert models_set_baseline_command(SimpleNamespace(plan="inline", task="1.1", json=False)) == 0
    diff = (root / ".snodo" / "baselines" / "inline" / "1.1" / "solution.diff").read_text()
    assert "one.txt" in diff
    assert "other.txt" not in diff


def test_set_baseline_finds_terminal_plan_task_without_jobs_directory(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "README.md").write_text("base\n")
    _git(root, "add", "README.md")
    _git(root, "commit", "-qm", "base")
    (root / ".snodo" / "plans" / "terminal").mkdir(parents=True)
    _merge_inline_task(root, "terminal", "1.1_slugify", "slug.py", "def slugify(): pass\n")
    task_state_dir = root / ".snodo" / "tasks" / "1.1_slugify"
    task_state_dir.mkdir(parents=True)
    (task_state_dir / "state.json").write_text(json.dumps({
        "task_id": "1.1_slugify",
        "status": "completed",
        "cost": {"provenance": {"model": "deepseek/deepseek-v4-pro", "coder": "opencode-cli"}},
    }))
    assert not (root / ".snodo" / "jobs").exists()
    monkeypatch.setattr("snodo.cli.commands.models_baseline.resolve_project_root", lambda: str(root))

    assert models_set_baseline_command(
        SimpleNamespace(plan="terminal", task="1.1_slugify", json=False)
    ) == 0
    baseline_dir = root / ".snodo" / "baselines" / "terminal" / "1.1_slugify"
    record = json.loads((baseline_dir / "baseline.json").read_text())
    diff = (baseline_dir / "solution.diff").read_text()
    assert record["model"] == "deepseek/deepseek-v4-pro"
    assert "usage" not in record
    assert record["change_size"]["files_changed"] == 1
    assert "slug.py" in diff
    assert "slugify" in diff


def test_set_baseline_uses_task_recorded_range_without_merge_audit_event(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "README.md").write_text("base\n")
    _git(root, "add", "README.md")
    _git(root, "commit", "-qm", "base")
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    (root / "solution.txt").write_text("recorded task solution\n")
    _git(root, "add", "solution.txt")
    _git(root, "commit", "-qm", "task solution")
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    (root / ".snodo" / "plans" / "recorded").mkdir(parents=True)
    task_dir = root / ".snodo" / "tasks" / "1.1"
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text(json.dumps({
        "task_id": "1.1",
        "status": "completed",
        "cost": {
            "change_size": {"base_sha": base_sha, "head_sha": head_sha, "paths": ["solution.txt"]},
            "provenance": {"model": "recorded/model", "coder": "test"},
        },
        "usage": [
            {"role": "coder", "input_tokens": 11, "output_tokens": 7, "duration_ms": 1500, "cost": 0.02},
            {"role": "validator", "input_tokens": 3, "output_tokens": 2, "duration_ms": 500, "cost": 0.01},
        ],
        "halt": {"coder_report": {"turns_used": 4}},
    }))
    monkeypatch.setattr("snodo.cli.commands.models_baseline.resolve_project_root", lambda: str(root))

    result = models_set_baseline_command(SimpleNamespace(plan="recorded", task="1.1", json=False))

    assert result == 0
    baseline = root / ".snodo" / "baselines" / "recorded" / "1.1"
    record = json.loads((baseline / "baseline.json").read_text())
    diff = (baseline / "solution.diff").read_text()
    assert record["change_size"]["base_sha"] == base_sha
    assert record["change_size"]["head_sha"] == head_sha
    assert record["usage"]["coder_turns"] == 4
    summary = record["usage"]["summary"]
    assert summary["rows"][0]["input_tokens"] == 11
    assert summary["rows"][0]["cost"] == 0.02
    assert summary["total"]["time_seconds"] == 2.0
    assert "recorded task solution" in diff


def test_set_baseline_uses_full_recorded_range_for_fast_forwarded_multicommit_task(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "README.md").write_text("base\n")
    _git(root, "add", "README.md")
    _git(root, "commit", "-qm", "base")
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    _git(root, "checkout", "-qb", "task/fast-forward")
    (root / "first.txt").write_text("first task commit\n")
    _git(root, "add", "first.txt")
    _git(root, "commit", "-qm", "first task commit")
    (root / "second.txt").write_text("second task commit\n")
    _git(root, "add", "second.txt")
    _git(root, "commit", "-qm", "second task commit")
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "--ff-only", "task/fast-forward")
    (root / ".snodo" / "plans" / "recorded").mkdir(parents=True)
    task_dir = root / ".snodo" / "tasks" / "1.2"
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text(json.dumps({
        "task_id": "1.2",
        "status": "completed",
        "cost": {
            "change_size": {
                "base_sha": base_sha, "head_sha": head_sha,
                "paths": ["first.txt", "second.txt"], "files_changed": 2,
            },
            "provenance": {"model": "recorded/model", "coder": "test"},
        },
    }))
    monkeypatch.setattr("snodo.cli.commands.models_baseline.resolve_project_root", lambda: str(root))

    result = models_set_baseline_command(SimpleNamespace(plan="recorded", task="1.2", json=False))

    assert result == 0
    baseline = root / ".snodo" / "baselines" / "recorded" / "1.2"
    record = json.loads((baseline / "baseline.json").read_text())
    diff = (baseline / "solution.diff").read_text()
    assert record["change_size"]["base_sha"] == base_sha
    assert record["change_size"]["head_sha"] == head_sha
    assert "first task commit" in diff
    assert "second task commit" in diff


def test_set_baseline_keeps_two_inline_tasks_on_their_own_merge_ranges(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "README.md").write_text("base\n")
    _git(root, "add", "README.md")
    _git(root, "commit", "-qm", "base")
    _write_inline_plan_job(root, "inline", ["shared-plan-range.txt"])
    _merge_inline_task(root, "inline", "1.1", "one.txt", "one\n")
    _merge_inline_task(root, "inline", "1.2", "two.txt", "two\n")
    monkeypatch.setattr("snodo.cli.commands.models_baseline.resolve_project_root", lambda: str(root))

    for task, own, other in (("1.1", "one.txt", "two.txt"), ("1.2", "two.txt", "one.txt")):
        assert models_set_baseline_command(SimpleNamespace(plan="inline", task=task, json=False)) == 0
        diff = (root / ".snodo" / "baselines" / "inline" / task / "solution.diff").read_text()
        assert own in diff
        assert other not in diff


def test_benchmark_run_uses_wave_spec_base_and_explicit_job(tmp_path, monkeypatch, capsys):
    root = tmp_path / "project"
    plan_dir = root / ".snodo" / "plans" / "demo"
    (plan_dir / "wave_1").mkdir(parents=True)
    (plan_dir / "plan.yml").write_text("name: demo\nwaves:\n  - id: 1\n    tasks: ['1.1_task']\n")
    (plan_dir / "wave_1" / "1.1_task_task.md").write_text("Do the task\n")
    baseline_dir = root / ".snodo" / "baselines" / "demo" / "1.1_task"
    baseline_dir.mkdir(parents=True)
    (baseline_dir / "baseline.json").write_text(json.dumps({
        "schema": "snodo.task-baseline.v1",
        "change_size": {"base_sha": "base-sha"},
    }))
    monkeypatch.setattr("snodo.cli.commands.models_benchmark.resolve_project_root", lambda: str(root))

    submitted = {}

    class FakeManager:
        def __init__(self, project_root):
            assert project_root == str(root)

        def submit(self, task_args):
            submitted.update(task_args)
            submitted["notice_before_submit"] = "Candidate: coder" in capsys.readouterr().err
            return "j_benchmark"

        def wait_for(self, job_id):
            assert job_id == "j_benchmark"
            return {"status": "completed"}

    monkeypatch.setattr("snodo.jobs.JobManager", FakeManager)
    monkeypatch.setattr(
        "snodo.cli.commands.plan_compare.compare_models_command",
        lambda args: (print(f"compared {args.job}") or 0),
    )
    result = models_benchmark_run_command(
        SimpleNamespace(plan="demo", task="1.1_task", model="candidate/model", json=False)
    )
    assert result == 0
    assert submitted["notice_before_submit"] is True
    assert submitted["base"] == "base-sha"
    assert submitted["description"] == "Do the task\n"
    assert submitted["benchmark"] is True
    assert submitted["retain_worktree"] is True
    assert submitted["branch"].startswith("benchmark/demo/1.1_task/")
    assert "compared j_benchmark" in capsys.readouterr().out


def test_benchmark_run_requires_baseline(tmp_path, monkeypatch, capsys):
    (tmp_path / ".snodo" / "plans" / "demo").mkdir(parents=True)
    monkeypatch.setattr("snodo.cli.commands.models_benchmark.resolve_project_root", lambda: str(tmp_path))
    result = models_benchmark_run_command(
        SimpleNamespace(plan="demo", task="1.1_task", model="candidate/model", json=False)
    )
    assert result == 1
    assert "baseline.json" in capsys.readouterr().err


def test_models_command_lists_command_reference_without_running_it(monkeypatch, capsys):
    """A command: reference counts as configured and is never resolved for listing."""
    from snodo.config import ProviderConfig

    provider = ProviderConfig(api_key_ref="command:security find-generic-password -s snodo-example -w")
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: {"example": provider})

    def fail(*args, **kwargs):
        raise AssertionError("provider listing must not run a command reference")

    monkeypatch.setattr("snodo.config.subprocess.run", fail)

    assert models_command(SimpleNamespace(provider=None, flush=False)) == 0
    out = capsys.readouterr().out
    assert "Configured providers:" in out
    assert "example" in out


def test_models_command_lists_env_reference_only_when_variable_is_set(monkeypatch, capsys):
    """An env: reference is listed when its variable is set, absent when it is not."""
    from snodo.config import ProviderConfig

    provider = ProviderConfig(api_key_ref="env:SNODO_MODELS_REFERENCE_TEST_KEY")
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: {"refenv": provider})
    monkeypatch.delenv("SNODO_MODELS_REFERENCE_TEST_KEY", raising=False)

    assert models_command(SimpleNamespace(provider=None, flush=False)) == 0
    assert "refenv" not in capsys.readouterr().out

    monkeypatch.setenv("SNODO_MODELS_REFERENCE_TEST_KEY", "reference-secret")
    assert models_command(SimpleNamespace(provider=None, flush=False)) == 0
    assert "refenv" in capsys.readouterr().out


def test_models_command_no_providers_configured(monkeypatch, capsys):
    """models_command informs user when no provider keys are configured."""
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: {})

    args = SimpleNamespace(provider=None, flush=False)
    res = models_command(args)

    assert res == 0
    out = capsys.readouterr().out
    assert "No providers configured." in out


def test_models_check_recovers_from_temperature_refusal(monkeypatch, capsys):
    """A model refusing temperature is still healthy when the call recovers."""
    monkeypatch.setattr(
        "snodo.cli.commands.models_cmd._configured_models",
        lambda: [("coder", "openai/temperature-limited")],
    )

    calls = []

    def canary(model, role="coder"):
        def completion(**kwargs):
            calls.append(kwargs.copy())
            if "temperature" in kwargs:
                error = RuntimeError("Unsupported parameter: 'temperature' is not supported")
                error.status_code = 400
                raise error

        run_canary_call(model, completion, role=role)

    monkeypatch.setattr("snodo.cli.commands.models_cmd._run_canary_call", canary)

    assert models_check_command(SimpleNamespace()) == 0
    out = capsys.readouterr().out
    assert "OK       openai/temperature-limited (coder)" in out
    assert len(calls) == 2
    assert "temperature" not in calls[1]


def test_models_check_classifier_recovers_from_unsupported_temperature_value(monkeypatch, capsys):
    """Classifier canaries share the production fallback for rejected parameters."""
    monkeypatch.setattr(
        "snodo.cli.commands.models_cmd._configured_models",
        lambda: [("classifier", "openai/temperature-limited")],
    )

    calls = []

    def canary(model, role="classifier"):
        def completion(**kwargs):
            calls.append(kwargs.copy())
            if "temperature" in kwargs:
                error = RuntimeError(
                    "Unsupported value: 'temperature' does not support 0.0 with this model. "
                    "Only the default (1) value is supported."
                )
                error.status_code = 400
                raise error

        run_canary_call(model, completion, role=role)

    monkeypatch.setattr("snodo.cli.commands.models_cmd._run_canary_call", canary)

    assert models_check_command(SimpleNamespace()) == 0
    out = capsys.readouterr().out
    assert "OK       openai/temperature-limited (classifier)" in out
    assert len(calls) == 2
    assert calls[0]["temperature"] == 0.0
    assert "temperature" not in calls[1]


def test_models_check_recovers_from_forced_tool_choice_refusal(monkeypatch, capsys):
    """A model refusing forced tool choice is still healthy when unforced."""
    monkeypatch.setattr(
        "snodo.cli.commands.models_cmd._configured_models",
        lambda: [("validator", "openai/unforced-tools")],
    )

    calls = []

    def canary(model, role="validator"):
        def completion(**kwargs):
            calls.append(kwargs.copy())
            if "tool_choice" in kwargs:
                error = RuntimeError("tool_choice is not supported by this provider")
                error.status_code = 400
                raise error

        run_canary_call(model, completion, role=role)

    monkeypatch.setattr("snodo.cli.commands.models_cmd._run_canary_call", canary)

    assert models_check_command(SimpleNamespace()) == 0
    out = capsys.readouterr().out
    assert "OK       openai/unforced-tools (validator)" in out
    assert len(calls) == 2
    assert "tool_choice" not in calls[1]


@pytest.mark.parametrize("reject_second", [False, True])
def test_models_check_validator_exercises_second_tool_turn(monkeypatch, capsys, reject_second):
    monkeypatch.setattr(
        "snodo.cli.commands.models_cmd._configured_models",
        lambda: [("validator", "openai/two-turn")],
    )
    calls = []

    def canary(model, role="validator"):
        def completion(**kwargs):
            calls.append(kwargs)
            if len(calls) == 2 and reject_second:
                raise RuntimeError("message shape rejected")
            return {"choices": [{"message": {
                "role": "assistant",
                "tool_calls": [{"id": "call-1", "type": "function", "function": {"name": "submit_verdict", "arguments": "{}"}}],
            }}]}

        run_canary_call(model, completion, role=role)

    monkeypatch.setattr("snodo.cli.commands.models_cmd._run_canary_call", canary)
    result = models_check_command(SimpleNamespace())
    output = capsys.readouterr().out
    assert len(calls) == (2 if reject_second else 2)
    if reject_second:
        assert result == 1
        assert "FAILED   openai/two-turn (validator): turn 2" in output
    else:
        assert result == 0
        assert "OK       openai/two-turn (validator)" in output
        assert calls[1]["messages"][-1] == {
            "role": "tool", "tool_call_id": "call-1", "content": "OK",
        }


def test_models_check_keeps_credential_rejection_failed(monkeypatch, capsys):
    """A credential rejection is not a recoverable parameter refusal."""
    monkeypatch.setattr(
        "snodo.cli.commands.models_cmd._configured_models",
        lambda: [("coder", "openai/bad-credential")],
    )

    def canary(model, role="coder"):
        def completion(**kwargs):
            error = RuntimeError("invalid_api_key: authentication failed")
            error.status_code = 401
            raise error

        run_canary_call(model, completion, role=role)

    monkeypatch.setattr("snodo.cli.commands.models_cmd._run_canary_call", canary)

    assert models_check_command(SimpleNamespace()) == 1
    out = capsys.readouterr().out
    assert "FAILED   openai/bad-credential (coder): turn 1 failed: invalid_api_key" in out


def test_canary_shapes_recon_and_classifier_like_real_calls():
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)

    run_canary_call("deepseek/deepseek-chat", completion, role="recon")
    recon = calls.pop()
    assert "tools" in recon and "tool_choice" not in recon
    assert recon["max_tokens"] == 64 and "temperature" not in recon

    run_canary_call("deepseek/deepseek-chat", completion, role="classifier")
    classifier = calls.pop()
    assert "tools" not in classifier and "tool_choice" not in classifier
    assert classifier["max_tokens"] > 1
    assert "response_format" not in classifier  # current LiteLLM has no support probe


def test_validator_canary_generic_tool_choice_rejection_falls_back():
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        if "tool_choice" in kwargs:
            error = RuntimeError("Thinking mode does not support this tool_choice")
            error.status_code = 400
            raise error

    run_canary_call("deepseek/deepseek-chat", completion, role="validator")
    assert len(calls) == 2
    assert calls[0]["tool_choice"]["function"]["name"] == "submit_verdict"
    assert "tool_choice" not in calls[1]
    assert any("provider could not enforce" in msg["content"] for msg in calls[1]["messages"])


def test_models_check_does_not_send_subprocess_coder_to_litellm(monkeypatch, capsys, tmp_path):
    """The CLI coder gets its own real prompt check, never a LiteLLM canary."""
    from snodo.cli.commands.models_check import check_configured_models
    from snodo.config import ProviderConfig
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("snodo.coders.availability.check_coder_available", lambda name: None)
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: {"openai": ProviderConfig(api_key="test")})
    monkeypatch.setattr("snodo.cli.commands.models_cmd._get_models", lambda *a, **k: [{"id": "gpt-4o"}])
    monkeypatch.setattr("snodo.coders.opencode_cli_adapter.OpenCodeCLIAdapter.run_prompt", lambda *a, **k: subprocess.CompletedProcess([], 0, "{}", ""))
    assert check_configured_models(lambda: [("coder", "opencode-cli/openai/gpt-4o")], lambda *a, **k: pytest.fail("must not use LiteLLM")) == 0
    assert "OK       opencode-cli/openai/gpt-4o (coder)" in capsys.readouterr().out


def test_models_check_opencode_cli_runs_in_clean_temp_and_hides_raw_output(monkeypatch, capsys, tmp_path):
    from snodo.cli.commands.models_check import check_configured_models
    from snodo.config import ProviderConfig
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("snodo.coders.availability.check_coder_available", lambda name: None)
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: {"openai": ProviderConfig(api_key="test")})
    monkeypatch.setattr("snodo.cli.commands.models_cmd._get_models", lambda *a, **k: [{"id": "gpt-4o"}])
    seen = {}

    def run_prompt(self, prompt, directory, timeout_seconds):
        from pathlib import Path
        seen.update(directory=Path(directory), prompt=prompt, timeout=timeout_seconds)
        return subprocess.CompletedProcess([], 0, "SECRET RAW OUTPUT", "")

    monkeypatch.setattr("snodo.coders.opencode_cli_adapter.OpenCodeCLIAdapter.run_prompt", run_prompt)
    assert check_configured_models(lambda: [("coder", "opencode-cli/openai/gpt-4o")], lambda *a, **k: pytest.fail()) == 0
    out = capsys.readouterr().out
    assert "OK       opencode-cli/openai/gpt-4o (coder)" in out
    assert "SECRET RAW OUTPUT" not in out
    assert seen["directory"] != tmp_path and not seen["directory"].exists()
    assert seen["prompt"] == "Reply with OK."


def test_models_check_opencode_cli_failure_reports_cli_error_and_nonzero(monkeypatch, capsys):
    from snodo.cli.commands.models_check import check_configured_models
    monkeypatch.setattr("snodo.coders.availability.check_coder_available", lambda name: None)
    monkeypatch.setattr("snodo.cli.commands.models_check._check_opencode_cli_model", lambda model: "")
    monkeypatch.setattr("snodo.coders.opencode_cli_adapter.OpenCodeCLIAdapter.run_prompt",
                        lambda *a, **k: subprocess.CompletedProcess([], 1, "SECRET", "\x1b[31mCLI FAILED:\x1b[0m nope\x01\n"))
    result = check_configured_models(lambda: [("coder", "opencode-cli/provider/model")], lambda *a, **k: pytest.fail())
    out = capsys.readouterr().out
    assert result == 1 and "FAILED" in out and "CLI FAILED: nope" in out
    assert "\x1b" not in out and "\x01" not in out
    assert "SECRET" not in out


def test_models_check_litellm_still_uses_canary_not_cli(monkeypatch, capsys):
    monkeypatch.setattr("snodo.cli.commands.models_cmd._configured_models", lambda: [("coder", "openai/model")])
    calls = []
    monkeypatch.setattr("snodo.cli.commands.models_cmd._run_canary_call", lambda model, **kw: calls.append(model))
    monkeypatch.setattr("snodo.coders.opencode_cli_adapter.OpenCodeCLIAdapter.run_prompt", lambda *a, **k: pytest.fail())
    assert models_check_command(SimpleNamespace()) == 0
    assert calls == ["openai/model"]


def test_opencode_cli_unconfigured_provider_is_not_failed(monkeypatch, capsys):
    from snodo.cli.commands.models_check import check_configured_models
    monkeypatch.setattr("snodo.coders.availability.check_coder_available", lambda name: None)
    monkeypatch.setattr("snodo.coders.opencode_cli_adapter.OpenCodeCLIAdapter.run_prompt",
                        lambda *a, **k: subprocess.CompletedProcess([], 0, "{}", ""))
    assert check_configured_models(lambda: [("coder", "opencode-cli/other/model")], lambda *a, **kw: pytest.fail()) == 0
    out = capsys.readouterr().out
    assert "OK" in out and "FAILED" not in out



def test_opencode_cli_unconfigured_provider_runs_and_reports_failure(monkeypatch, capsys):
    """An unconfigured provider is only a catalog hint; the CLI verdict still wins."""
    from snodo.cli.commands.models_check import check_configured_models
    monkeypatch.setattr("snodo.coders.availability.check_coder_available", lambda name: None)
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: {})
    monkeypatch.setattr(
        "snodo.coders.opencode_cli_adapter.OpenCodeCLIAdapter.run_prompt",
        lambda *a, **k: subprocess.CompletedProcess([], 1, "", "provider refused"),
    )

    result = check_configured_models(
        lambda: [("coder", "opencode-cli/missing/model")],
        lambda *a, **kw: pytest.fail("OpenCode CLI models must not use LiteLLM"),
    )

    output = capsys.readouterr().out
    assert result == 1
    assert "FAILED   opencode-cli/missing/model (coder)" in output
    assert "provider refused" in output
    assert "not configured in snodo" in output



def test_opencode_cli_model_absent_from_snodo_list_is_failure_hint(monkeypatch, capsys):
    from snodo.cli.commands.models_check import check_configured_models
    from snodo.config import ProviderConfig
    monkeypatch.setattr("snodo.coders.availability.check_coder_available", lambda name: None)
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: {"ocgo": ProviderConfig(api_key="test")})
    monkeypatch.setattr("snodo.cli.commands.models_cmd._get_models", lambda *args, **kwargs: [{"id": "another-model"}])
    monkeypatch.setattr("snodo.coders.opencode_cli_adapter.OpenCodeCLIAdapter.run_prompt",
                        lambda *a, **k: subprocess.CompletedProcess([], 1, "", "CLI error"))
    assert check_configured_models(lambda: [("coder", "opencode-cli/ocgo/qwen3.8-flash")], lambda *a, **kw: pytest.fail()) == 1
    out = capsys.readouterr().out
    assert "NOT FOUND" in out and "CLI error" in out


def test_models_command_unconfigured_provider_failure(mock_providers_config, monkeypatch, capsys):
    """models_command returns 1 when requested provider is not configured."""
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: mock_providers_config)

    args = SimpleNamespace(provider="nonexistent", flush=False)
    res = models_command(args)

    assert res == 1
    err = capsys.readouterr().err
    assert "Provider not configured: nonexistent" in err


# ============================================================================
# 2. Model listing & discovery tests
# ============================================================================

def test_models_command_provider_models_happy_path(mock_providers_config, monkeypatch, capsys):
    """models_command lists discovered models for a provider."""
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: mock_providers_config)

    sample_models = [
        {"id": "gpt-4o", "full_string": "openai/gpt-4o", "context_window": 128000},
        {"id": "gpt-3.5-turbo", "full_string": "openai/gpt-3.5-turbo", "context_window": 16384},
    ]
    monkeypatch.setattr("snodo.cli.commands.models_cmd._get_models", lambda p, pc, force_refresh: sample_models)

    args = SimpleNamespace(provider="openai", flush=False)
    res = models_command(args)

    assert res == 0
    out = capsys.readouterr().out
    assert "Provider: openai" in out
    assert "openai/gpt-4o" in out
    assert "2 model(s) from openai" in out


def test_models_command_no_models_discovered(mock_providers_config, monkeypatch, capsys):
    """models_command prints message when no models are discovered."""
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: mock_providers_config)
    monkeypatch.setattr("snodo.cli.commands.models_cmd._get_models", lambda p, pc, force_refresh: [])

    args = SimpleNamespace(provider="openai", flush=False)
    res = models_command(args)

    assert res == 0
    out = capsys.readouterr().out
    assert "No models discovered for openai" in out


def test_generic_openai_compatible_discovery_stubbed(mock_providers_config, monkeypatch, tmp_path, capsys):
    """Generic OpenAI-compatible discovery path against a stubbed httpx endpoint (Ollama Cloud)."""
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_home", lambda: tmp_path)
    monkeypatch.setattr("snodo.cli.commands.models_cmd.resolve_home", lambda: tmp_path)
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: mock_providers_config)
    monkeypatch.setattr("snodo.infrastructure.model_catalog.lookup", lambda name: {})

    mock_response = MagicMock()
    mock_response.json.return_value = {
        "data": [
            {"id": "llama3:8b", "display_name": "Llama 3 8B", "context_window": 8192},
        ]
    }
    mock_response.raise_for_status = MagicMock()

    mock_httpx = MagicMock()
    mock_httpx.get.return_value = mock_response
    monkeypatch.setitem(__import__("sys").modules, "httpx", mock_httpx)

    args = SimpleNamespace(provider="ollama", flush=True)
    res = models_command(args)

    assert res == 0
    out = capsys.readouterr().out
    assert "ollama/llama3:8b" in out
    assert mock_httpx.get.called
    call_url = mock_httpx.get.call_args_list[0][0][0]
    assert call_url == "http://localhost:11434/v1/models"


def test_models_retries_empty_discovery_without_flush(monkeypatch, tmp_path, capsys):
    from snodo.config import ConfigManager

    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {"openai": object()})
    monkeypatch.setattr("snodo.cli.commands.models_cmd._CACHE_DIR", tmp_path / "models")
    calls = []

    class DiscoveredModel:
        def __init__(self, model_id):
            self.model_id = model_id

        def model_dump(self):
            return {"id": self.model_id, "full_string": f"openai/{self.model_id}"}

    def discover(_pc):
        calls.append(None)
        return [] if len(calls) == 1 else [DiscoveredModel("gpt-4o")]

    dispatch = __import__(
        "snodo.infrastructure.model_discovery", fromlist=["_DISCOVERY_DISPATCH"]
    )._DISCOVERY_DISPATCH
    monkeypatch.setitem(dispatch, "openai", discover)

    assert models_command(SimpleNamespace(provider="openai", flush=False)) == 0
    assert "No models discovered for openai" in capsys.readouterr().out
    assert models_command(SimpleNamespace(provider="openai", flush=False)) == 0
    assert "openai/gpt-4o" in capsys.readouterr().out
    assert len(calls) == 2


def test_models_caches_non_empty_discovery(monkeypatch, tmp_path, capsys):
    from snodo.config import ConfigManager

    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {"openai": object()})
    monkeypatch.setattr("snodo.cli.commands.models_cmd._CACHE_DIR", tmp_path / "models")
    calls = []

    class DiscoveredModel:
        def model_dump(self):
            return {"id": "gpt-4o", "full_string": "openai/gpt-4o"}

    def discover(_pc):
        calls.append(None)
        return [DiscoveredModel()]

    dispatch = __import__(
        "snodo.infrastructure.model_discovery", fromlist=["_DISCOVERY_DISPATCH"]
    )._DISCOVERY_DISPATCH
    monkeypatch.setitem(dispatch, "openai", discover)

    assert models_command(SimpleNamespace(provider="openai", flush=False)) == 0
    capsys.readouterr()
    assert models_command(SimpleNamespace(provider="openai", flush=False)) == 0
    assert "openai/gpt-4o" in capsys.readouterr().out
    assert len(calls) == 1


def test_get_models_discovery_exception_fallback(mock_providers_config, monkeypatch, capsys):
    """_get_models prints error on discovery failure and falls back to cache."""
    pc = mock_providers_config["openai"]

    def failing_discover(pc):
        raise RuntimeError("Network timeout")

    monkeypatch.setitem(
        __import__("snodo.infrastructure.model_discovery", fromlist=["_DISCOVERY_DISPATCH"])._DISCOVERY_DISPATCH,
        "openai",
        failing_discover,
    )
    monkeypatch.setattr("snodo.cli.commands.models_cmd._read_cache", lambda p: [{"id": "cached-model", "full_string": "openai/cached-model"}])

    models = _get_models("openai", pc, force_refresh=True)

    assert len(models) == 1
    assert models[0]["id"] == "cached-model"
    err = capsys.readouterr().err
    assert "Discovery failed: Network timeout" in err


# ============================================================================
# 3. Cache reading & writing tests
# ============================================================================

def test_cache_write_and_read(tmp_path, monkeypatch):
    """_write_cache and _read_cache persist and read model discovery cache."""
    monkeypatch.setattr("snodo.cli.commands.models_cmd.resolve_home", lambda: tmp_path)
    monkeypatch.setattr("snodo.cli.commands.models_cmd._CACHE_DIR", tmp_path / "models")

    models_data = [{"id": "m1", "full_string": "prov/m1"}]
    _write_cache("prov", models_data)

    cached = _read_cache("prov")
    assert cached == models_data


def test_read_cache_expired_or_corrupt(tmp_path, monkeypatch):
    """_read_cache returns None when cache file is missing, expired, or corrupt."""
    monkeypatch.setattr("snodo.cli.commands.models_cmd.resolve_home", lambda: tmp_path)
    cache_dir = tmp_path / "models"
    monkeypatch.setattr("snodo.cli.commands.models_cmd._CACHE_DIR", cache_dir)

    # Missing
    assert _read_cache("missing") is None

    # Corrupt
    cache_dir.mkdir(parents=True, exist_ok=True)
    corrupt_file = cache_dir / "corrupt.json"
    corrupt_file.write_text("{invalid json")
    assert _read_cache("corrupt") is None


# ============================================================================
# 4. Discrete filtering tests
# ============================================================================

def test_apply_discrete_filters(monkeypatch):
    """_apply_discrete_filters filters models using shell-safe parameters."""
    models = [
        {"id": "gpt-4o", "display_name": "GPT-4o", "full_string": "openai/gpt-4o", "context_window": 128000},
        {"id": "gpt-3.5-turbo", "display_name": "GPT-3.5 Turbo", "full_string": "openai/gpt-3.5-turbo", "context_window": 16384},
        {"id": "claude-3-opus", "display_name": "Claude 3 Opus", "full_string": "anthropic/claude-3-opus", "context_window": 200000},
    ]

    # Filter by ID substring
    filtered = _apply_discrete_filters(models, id_contains="gpt")
    assert len(filtered) == 2

    filtered_exact = _apply_discrete_filters(
        [{"id": "gemini-3.1-flash-lite"},
         {"id": "gemini-3.1-flash-lite-preview"},
         {"id": "gemini-3.1-flash-lite-image"}],
        model_id="gemini-3.1-flash-lite",
    )
    assert [m["id"] for m in filtered_exact] == ["gemini-3.1-flash-lite"]

    # Filter by min context
    filtered_ctx = _apply_discrete_filters(models, min_context=100000)
    assert len(filtered_ctx) == 2
    assert {m["id"] for m in filtered_ctx} == {"gpt-4o", "claude-3-opus"}

    # Mock litellm costs
    mock_litellm = MagicMock()
    mock_litellm.model_cost = {
        "openai/gpt-4o": {"input_cost_per_token": 0.000005, "output_cost_per_token": 0.000015},
        "openai/gpt-3.5-turbo": {"input_cost_per_token": 0.0000015, "output_cost_per_token": 0.000002},
    }
    monkeypatch.setitem(__import__("sys").modules, "litellm", mock_litellm)

    # Max output cost <= $10 per 1M
    filtered_cost = _apply_discrete_filters(models, max_output_cost=10.0)
    assert len(filtered_cost) == 1
    assert filtered_cost[0]["id"] == "gpt-3.5-turbo"


def test_models_command_no_filters_matched(mock_providers_config, monkeypatch, capsys):
    """models_command prints message when filters exclude all models."""
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: mock_providers_config)
    sample_models = [{"id": "gpt-4o", "full_string": "openai/gpt-4o", "context_window": 128000}]
    monkeypatch.setattr("snodo.cli.commands.models_cmd._get_models", lambda p, pc, force_refresh: sample_models)

    args = SimpleNamespace(
        provider="openai",
        flush=False,
        id_contains="nonexistent_model",
        max_output_cost=None,
        min_output_cost=None,
        max_input_cost=None,
        min_context=None,
    )
    res = models_command(args)

    assert res == 0
    assert "No models matched the specified filters." in capsys.readouterr().out


# ============================================================================
# 5. Lookup & Typer registration tests
# ============================================================================

def test_lookup_price_and_context(monkeypatch):
    """_lookup_price and _lookup_context query catalog for metadata."""
    mock_lookup = MagicMock(return_value={
        "input_cost": 0.1, "output_cost": 0.3, "context": 131072,
        "found": True, "cost_unit": "per_1m",
    })
    monkeypatch.setattr("snodo.infrastructure.model_catalog.lookup", mock_lookup)

    inp, outp = _lookup_price("openai/gpt-4o")
    assert inp == "$0.10"
    assert outp == "$0.30"

    ctx_str = _lookup_context("openai/gpt-4o")
    assert ctx_str == "128K"


def test_lookup_price_respects_published_unit(monkeypatch):
    """A per-token price (litellm fallback) is scaled to per-1M; a per-1M
    price (models.dev) is printed at its true magnitude."""
    monkeypatch.setattr("snodo.infrastructure.model_catalog.lookup", MagicMock(return_value={
        "input_cost": 0.000005, "output_cost": 0.000015, "context": 0,
        "found": True, "cost_unit": "per_token",
    }))
    inp, outp = _lookup_price("openai/gpt-4o")
    assert inp == "$5.00"
    assert outp == "$15.00"

    monkeypatch.setattr("snodo.infrastructure.model_catalog.lookup", MagicMock(return_value={
        "input_cost": 0.1, "output_cost": 0.3, "context": 0,
        "found": True, "cost_unit": "per_1m",
    }))
    inp, outp = _lookup_price("openai/@cf/google/gemma-4-26b-a4b-it")
    assert inp == "$0.10"
    assert outp == "$0.30"


def test_lookup_price_distinguishes_absent_kinds(monkeypatch):
    """A model found with no published price prints 'none published'; a model
    not found at all prints 'unknown'."""
    monkeypatch.setattr("snodo.infrastructure.model_catalog.lookup", MagicMock(return_value={
        "input_cost": "unknown", "output_cost": "unknown", "context": 0,
        "found": True, "cost_unit": "per_1m",
    }))
    inp, outp = _lookup_price("ollama/deepseek-v4-flash:0731")
    assert inp == "none published"
    assert outp == "none published"

    monkeypatch.setattr("snodo.infrastructure.model_catalog.lookup", MagicMock(return_value={
        "input_cost": "unknown", "output_cost": "unknown", "context": 0,
        "found": False, "cost_unit": "per_1m",
    }))
    inp, outp = _lookup_price("ollama/not-in-catalog")
    assert inp == "unknown"
    assert outp == "unknown"


def test_format_context_renders_k_and_m():
    """Context windows render in K/M while the exact value stays available."""
    assert _format_context(1048576) == "1M"
    assert _format_context(262144) == "256K"
    assert _format_context(8192) == "8K"
    assert _format_context(999) == "999"


def test_cli_register_models(mock_providers_config, monkeypatch):
    """Typer app registration exposes models command."""
    app = typer.Typer()
    register(app)

    runner = CliRunner()
    monkeypatch.setattr("snodo.config.ConfigManager.get_providers", lambda self: mock_providers_config)

    res = runner.invoke(app, [])
    assert res.exit_code == 0


@pytest.mark.parametrize("exit_code,stdout,stderr,expected", [
    (0, '{"type":"text","text":"OK"}\n', "", (True, None)),
    (1, '{"type":"error","message":"provider refused"}\n', "failure", (False, "provider refused")),
    (1, "", "first line\nlast line\n", (False, "last line")),
    (7, "", "", (False, "OpenCode CLI exited with code 7")),
    (0, '{"type":"error","message":"clean exit refusal"}\n', "", (False, "clean exit refusal")),
])
def test_judge_opencode_cli_run(exit_code, stdout, stderr, expected):
    from snodo.cli.commands.models_check import _judge_opencode_cli_run

    assert _judge_opencode_cli_run(exit_code, stdout, stderr) == expected


def test_judge_opencode_cli_run_bounds_error_reason():
    from snodo.cli.commands.models_check import _judge_opencode_cli_run

    stdout = json.dumps({"type": "error", "message": "x" * 1000})
    healthy, reason = _judge_opencode_cli_run(1, stdout, "")
    assert healthy is False
    assert len(reason) == 200
    assert reason.endswith("...")


def test_set_baseline_missing_model_and_coder_provenance_is_visible(tmp_path, monkeypatch, capsys):
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    (root / "README.md").write_text("base\n")
    _git(root, "add", "README.md")
    _git(root, "commit", "-qm", "base")
    base_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    (root / "solution.txt").write_text("solution\n")
    _git(root, "add", "solution.txt")
    _git(root, "commit", "-qm", "solution")
    head_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    (root / ".snodo" / "plans" / "missing-provenance").mkdir(parents=True)
    job_dir = root / ".snodo" / "jobs" / "j_missing_provenance"
    job_dir.mkdir(parents=True)
    (job_dir / "task.json").write_text(json.dumps({"task_id": "1.1", "task_plan": "missing-provenance"}))
    (job_dir / "state.json").write_text(json.dumps({
        "status": "completed",
        "cost": {"change_size": {"base_sha": base_sha, "head_sha": head_sha, "paths": ["solution.txt"]}},
    }))
    monkeypatch.setattr("snodo.cli.commands.models_baseline.resolve_project_root", lambda: str(root))

    result = models_set_baseline_command(SimpleNamespace(plan="missing-provenance", task="1.1", json=False))

    assert result == 0
    output = capsys.readouterr().out
    assert "model: unknown" in output
    assert "usage summary: unavailable" in output
    record = json.loads((root / ".snodo/baselines/missing-provenance/1.1/baseline.json").read_text())
    assert record["model"] is None
    assert record["coder"] is None
    assert "usage" not in record
