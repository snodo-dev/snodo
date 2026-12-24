"""CLI wiring tests for benchmarking several models from one --benchmark value."""

from types import SimpleNamespace

import pytest

from snodo.cli.commands import models_benchmark_multi, models_cmd
from snodo.cli.commands.models_cmd import models_benchmark_command


def _args(**overrides):
    base = dict(
        benchmark=True,
        benchmark_model=None,
        provider=None,
        id=None,
        json=False,
        flush=False,
        benchmark_runs=1,
        benchmark_workload="default",
        context_tokens=None,
        id_contains=None,
        max_output_cost=None,
        min_output_cost=None,
        max_input_cost=None,
        min_context=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def test_three_model_list_runs_multi_model_benchmark(monkeypatch):
    seen = {}
    prompt = "benchmark prompt"
    call = lambda model, prompt: {}  # noqa: E731

    def fake_runner(args, names, passed_prompt, passed_call):
        seen.update(args=args, names=names, prompt=passed_prompt, call=passed_call)
        return 0

    monkeypatch.setattr(models_benchmark_multi, "run_multi_model_benchmark", fake_runner)
    monkeypatch.setattr(models_cmd, "_load_benchmark_prompt", lambda: prompt)
    monkeypatch.setattr(models_cmd, "_run_benchmark_call", call)
    args = _args(benchmark_model="m5/qwen4,m5/mistral5-nano,m5/glimmer")

    assert models_benchmark_command(args) == 0
    assert seen["args"] is args
    assert seen["names"] == ["m5/qwen4", "m5/mistral5-nano", "m5/glimmer"]
    assert seen["prompt"] == prompt
    assert seen["call"] is call


def test_trailing_comma_reports_error_without_calling_runner(monkeypatch, capsys):
    def fail_runner(*args, **kwargs):
        raise AssertionError("multi-model runner must not run for a malformed list")

    monkeypatch.setattr(models_benchmark_multi, "run_multi_model_benchmark", fail_runner)
    args = _args(benchmark_model="m5/qwen4,m5/mistral5-nano,")

    assert models_benchmark_command(args) == 1
    assert "must not contain empty entries" in capsys.readouterr().err


def test_trailing_comma_reports_json_error(monkeypatch, capsys):
    def fail_runner(*args, **kwargs):
        raise AssertionError("multi-model runner must not run for a malformed list")

    monkeypatch.setattr(models_cmd, "run_multi_model_benchmark", fail_runner)
    args = _args(benchmark_model="m5/qwen4,", json=True)

    assert models_benchmark_command(args) == 1
    assert '"schema": "snodo.models-benchmark.v1"' in capsys.readouterr().out


@pytest.mark.parametrize(
    "overrides",
    [{"provider": "m5"}, {"id": "qwen4"}, {"provider": "m5", "id": "qwen4"}],
)
def test_model_list_rejects_provider_or_id(monkeypatch, capsys, overrides):
    def fail_runner(*args, **kwargs):
        raise AssertionError("multi-model runner must not run with conflicting flags")

    monkeypatch.setattr(models_cmd, "run_multi_model_benchmark", fail_runner)
    args = _args(benchmark_model="m5/qwen4,m5/mistral5-nano", **overrides)

    assert models_benchmark_command(args) == 1
    assert (
        "Use --benchmark with a comma separated <provider>/<model> list, "
        "or --provider and --id, not both."
    ) in capsys.readouterr().err


def test_single_name_still_uses_single_model_path(monkeypatch):
    def fail_runner(*args, **kwargs):
        raise AssertionError("single model must not take the multi-model path")

    monkeypatch.setattr(models_cmd, "run_multi_model_benchmark", fail_runner)
    monkeypatch.setattr(
        "snodo.config.ConfigManager.get_providers",
        lambda self: {"m5": SimpleNamespace(api_key="test")},
    )
    monkeypatch.setattr(
        models_cmd,
        "_get_models",
        lambda *a, **k: [{"id": "qwen4", "full_string": "m5/qwen4"}],
    )
    monkeypatch.setattr(models_cmd, "_load_benchmark_prompt", lambda: "prompt")
    calls = []
    monkeypatch.setattr(models_cmd, "_run_benchmark_call", lambda model, prompt: calls.append(model) or {
        "output_tokens": 2,
        "prompt_tokens": 1,
        "counts_basis": "test",
        "time_to_first_token": 0.1,
        "wall_seconds": 0.2,
        "decode_tok_per_sec": 10.0,
        "overall_tok_per_sec": 10.0,
    })
    args = _args(benchmark_model="m5/qwen4")

    assert models_benchmark_command(args) == 0
    assert calls == ["m5/qwen4"]


def test_duplicate_single_name_list_uses_single_model_path(monkeypatch):
    def fail_runner(*args, **kwargs):
        raise AssertionError("a one-name list must use the single-model path")

    monkeypatch.setattr(models_cmd, "run_multi_model_benchmark", fail_runner)
    monkeypatch.setattr(
        "snodo.config.ConfigManager.get_providers",
        lambda self: {"m5": SimpleNamespace(api_key="test")},
    )
    monkeypatch.setattr(
        models_cmd,
        "_get_models",
        lambda *a, **k: [{"id": "qwen4", "full_string": "m5/qwen4"}],
    )
    monkeypatch.setattr(models_cmd, "_load_benchmark_prompt", lambda: "prompt")
    calls = []
    monkeypatch.setattr(models_cmd, "_run_benchmark_call", lambda model, prompt: calls.append(model) or {
        "output_tokens": 2,
        "prompt_tokens": 1,
        "counts_basis": "test",
        "time_to_first_token": 0.1,
        "wall_seconds": 0.2,
        "decode_tok_per_sec": 10.0,
        "overall_tok_per_sec": 10.0,
    })
    args = _args(benchmark_model="m5/qwen4,m5/qwen4")

    assert models_benchmark_command(args) == 0
    assert calls == ["m5/qwen4"]
