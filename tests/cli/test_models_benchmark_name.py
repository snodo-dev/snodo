"""Validation tests for the benchmark provider/model shorthand."""

from types import SimpleNamespace

import pytest

from snodo.cli.commands import models_benchmark_name
from snodo.cli.commands.models_benchmark_name import (
    is_model_list,
    resolve_benchmark_name,
    split_benchmark_models,
)


OPENROUTER_MODELS = [
    {"provider": "openrouter", "id": "vendor/model-a", "full_string": "openrouter/vendor/model-a"},
    {"provider": "openrouter", "id": "vendor/model-b", "full_string": "openrouter/vendor/model-b"},
]


def _configure_openrouter(monkeypatch):
    class Config:
        def get_providers(self):
            return {"openrouter": object()}

    monkeypatch.setattr("snodo.config.ConfigManager", Config)
    return lambda provider, config, force_refresh=False: OPENROUTER_MODELS


@pytest.mark.parametrize(
    ("value", "expected"),
    [("openai/gpt-4o", ("openai", "gpt-4o")),
     ("router/vendor/model", ("router", "vendor/model")),
     ("openrouter/vendor/model-a", ("openrouter", "vendor/model-a"))],
)
def test_resolve_benchmark_name(value, expected):
    args = SimpleNamespace(benchmark_model=value, provider=None, id=None)
    assert resolve_benchmark_name(args) == expected
    assert args.id == expected[1]


def test_openrouter_benchmark_selects_full_name_once(monkeypatch):
    get_models = _configure_openrouter(monkeypatch)
    args = SimpleNamespace(id="vendor/model-a", flush=False)
    selected = models_benchmark_name.select_benchmark_model(
        "openrouter", args, get_models=get_models,
        apply_filters=lambda models, **kwargs: [m for m in models if m["id"] == kwargs["model_id"]],
    )
    assert selected == "openrouter/vendor/model-a"


def test_openrouter_ambiguity_lists_copyable_full_names(monkeypatch, capsys):
    get_models = _configure_openrouter(monkeypatch)
    args = SimpleNamespace(id_contains="vendor", id=None, flush=False)
    selected = models_benchmark_name.select_benchmark_model(
        "openrouter", args, get_models=get_models,
        apply_filters=lambda models, **kwargs: [m for m in models if kwargs["id_contains"] in m["id"]],
    )
    assert selected is None
    error = capsys.readouterr().err
    assert "openrouter/vendor/model-a" in error
    assert "openrouter/vendor/model-b" in error


@pytest.mark.parametrize("value", ["vendor/model-a", "openrouter/vendor/model-a"])
def test_resolve_openrouter_benchmark_name(value):
    args = SimpleNamespace(benchmark_model=f"openrouter/{value}", provider=None, id=None)
    assert resolve_benchmark_name(args) == ("openrouter", value)


@pytest.mark.parametrize("value", ["", "noslash", "/model", "provider/"])
def test_resolve_benchmark_name_rejects_malformed(value):
    args = SimpleNamespace(benchmark_model=value, provider=None, id=None)
    with pytest.raises(ValueError, match="benchmark model"):
        resolve_benchmark_name(args)


@pytest.mark.parametrize(
    ("provider", "model_id"), [("openai", None), (None, "gpt-4o")]
)
def test_resolve_benchmark_name_rejects_conflicting_flags(provider, model_id):
    args = SimpleNamespace(
        benchmark_model="openai/gpt-4o", provider=provider, id=model_id,
    )
    with pytest.raises(ValueError, match="Use --benchmark"):
        resolve_benchmark_name(args)


def test_is_model_list_detects_commas():
    assert is_model_list("m5/qwen4,m5/mistral5-nano")
    assert not is_model_list("m5/qwen4")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("m5/qwen4", ["m5/qwen4"]),
        ("m5/qwen4,m5/mistral5-nano,m5/glimmer", ["m5/qwen4", "m5/mistral5-nano", "m5/glimmer"]),
        (" m5/qwen4 , m5/mistral5-nano ", ["m5/qwen4", "m5/mistral5-nano"]),
        ("m5/qwen4,m5/mistral5-nano,m5/qwen4", ["m5/qwen4", "m5/mistral5-nano"]),
        ("router/vendor/model,m5/glimmer", ["router/vendor/model", "m5/glimmer"]),
    ],
)
def test_split_benchmark_models(value, expected):
    assert split_benchmark_models(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "m5/qwen4,",
        "m5/qwen4,,m5/glimmer",
        "noslash,m5/glimmer",
        "/model,m5/glimmer",
        "provider/,m5/glimmer",
        "m5/qwen4,/model",
    ],
)
def test_split_benchmark_models_rejects_malformed(value):
    with pytest.raises(ValueError, match="benchmark model"):
        split_benchmark_models(value)
