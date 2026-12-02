"""Per-validator Jev model selection tests."""

import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task
from snodo.validators.runner import run_validators


DEFAULT = "configured/default"
CANDIDATES = [DEFAULT, "candidate/a", "candidate/b"]


def _config(models=None):
    values = models if models is not None else CANDIDATES
    return SimpleNamespace(
        max_tokens=100, max_tool_turns=2,
        model_names=lambda: values, model_notes=lambda: {},
    )


def _policy(applied_to=("validators",), selector="jev"):
    return SimpleNamespace(selector=selector, applied_to=applied_to, objective="quality")


def _install(monkeypatch, chooser):
    module = ModuleType("snodo_validator_tool_jev.selector")
    module.choose_model = chooser
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", module)
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (_policy(), None))


def _run(validators, config=None, completion=None, progress=None):
    contexts = []
    def dispatch(v, ctx, reg):
        contexts.append((v.validator_id, ctx.model, ctx.completion_fn))
        from snodo.core.interfaces import ValidatorResult
        return ValidatorResult(validator_id=v.validator_id, severity="pass", justification="ok")
    run_validators(
        MagicMock(), validators, Task(id="task", spec="task spec", root_spec="root spec"),
        completion_fn=completion, default_model=DEFAULT, validator_config=config or _config(),
        dispatch_fn=dispatch, progress_cb=progress,
    )
    return contexts


def test_per_validator_choice_binds_model_and_completion(monkeypatch):
    from functools import partial
    seen = []
    def chooser(candidates, objective, text, descriptions=None):
        seen.append(text)
        return SimpleNamespace(model="candidate/a" if "alpha" in text else "candidate/b", decided_by="jev")
    _install(monkeypatch, chooser)
    def base(**kwargs):
        return kwargs
    completion = partial(base, model=DEFAULT)
    contexts = _run([Validator(validator_id="a", validator_type="x", criteria=["alpha"]), Validator(validator_id="b", validator_type="x", criteria=["beta"])], completion=completion)
    assert [item[1] for item in contexts] == ["candidate/a", "candidate/b"]
    assert [item[2]()["model"] for item in contexts] == ["candidate/a", "candidate/b"]
    assert all("root spec" in text for text in seen)


def test_pinned_model_wins_selection(monkeypatch):
    calls = []
    def chooser(candidates, objective, text, descriptions=None):
        calls.append(text)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    _install(monkeypatch, chooser)
    contexts = _run([Validator(validator_id="pinned", validator_type="x", model="pinned/model")])
    assert contexts[0][1] == "pinned/model"
    assert calls == []


def test_set_model_override_wins_selection(monkeypatch):
    _install(monkeypatch, lambda candidates, objective, text, descriptions=None: SimpleNamespace(model="candidate/a", decided_by="jev"))
    contexts = []
    def dispatch(v, ctx, reg):
        contexts.append((v.validator_id, ctx.model))
        from snodo.core.interfaces import ValidatorResult
        return ValidatorResult(validator_id=v.validator_id, severity="pass", justification="ok")
    issuer = MagicMock()
    issuer.find_set_model_overrides.return_value = [{"scope": "validator:overridden", "proposed_model": "override/model"}]
    run_validators(MagicMock(), [Validator(validator_id="overridden", validator_type="x"), Validator(validator_id="other", validator_type="x")], Task(id="t", spec="spec"), default_model=DEFAULT, validator_config=_config(), authorized_decisions=["decision"], decision_issuer=issuer, dispatch_fn=dispatch)
    assert dict(contexts)["overridden"] == "override/model"
    assert dict(contexts)["other"] == "candidate/a"


def test_default_choice_warns_once_and_uses_configured_model(monkeypatch, capsys):
    def chooser(candidates, objective, text, descriptions=None):
        return SimpleNamespace(model=candidates[0], decided_by="default")
    _install(monkeypatch, chooser)
    contexts = _run([Validator(validator_id="a", validator_type="x"), Validator(validator_id="b", validator_type="x")])
    assert [c[1] for c in contexts] == [DEFAULT, DEFAULT]
    assert capsys.readouterr().err.count("Warning:") == 1


@pytest.mark.parametrize("case", ["applied_to", "single", "no_selector", "unimportable"])
def test_no_selection_cases(monkeypatch, case):
    calls = []
    def chooser(candidates, objective, text, descriptions=None):
        calls.append(text)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    _install(monkeypatch, chooser)
    config = _config([DEFAULT]) if case == "single" else _config()
    policy = _policy(applied_to=("recon",) if case == "applied_to" else ("validators",), selector=None if case == "no_selector" else "jev")
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (policy, None))
    if case == "unimportable":
        monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", None)
    contexts = _run([Validator(validator_id="a", validator_type="x")], config=config)
    assert contexts[0][1] == DEFAULT
    assert calls == []


def test_notes_preferred_and_catalog_descriptions_used(monkeypatch):
    received = {}
    def chooser(candidates, objective, text, descriptions=None):
        received.update(descriptions)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    _install(monkeypatch, chooser)
    config = _config()
    config.model_notes = lambda: {DEFAULT: "configured note"}
    monkeypatch.setattr("snodo.infrastructure.model_catalog.describe", lambda model: f"catalog {model}")
    _run([Validator(validator_id="a", validator_type="x")], config=config)
    assert received == {DEFAULT: "configured note", "candidate/a": "catalog candidate/a", "candidate/b": "catalog candidate/b"}


@pytest.mark.parametrize("reason", ["unreadable", "invalid"])
def test_bad_selection_config_does_not_fail(monkeypatch, reason):
    calls = []
    def chooser(candidates, objective, text, descriptions=None):
        calls.append(text)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    _install(monkeypatch, chooser)
    def resolve(root):
        if reason == "unreadable":
            raise OSError("unreadable")
        return None, "invalid config"
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", resolve)
    contexts = _run([Validator(validator_id="a", validator_type="x")])
    assert contexts[0][1] == DEFAULT
    assert calls == []


def test_selection_preserves_dispatch_order(monkeypatch):
    _install(monkeypatch, lambda candidates, objective, text, descriptions=None: SimpleNamespace(model="candidate/a", decided_by="jev"))
    from concurrent.futures import ThreadPoolExecutor as OriginalExecutor
    submitted = []
    class RecordingExecutor(OriginalExecutor):
        def submit(self, fn, *args, **kwargs):
            if getattr(fn, "__name__", "") == "_dispatch_with_progress":
                submitted.append(args[0].validator_id)
            return super().submit(fn, *args, **kwargs)
    monkeypatch.setattr("snodo.validators.runner.ThreadPoolExecutor", RecordingExecutor)
    validators = [Validator(validator_id=str(i), validator_type="x") for i in range(5)]
    _run(validators)
    selected_order = list(submitted)

    submitted.clear()
    def no_selection(root):
        return _policy(applied_to=("recon",)), None
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", no_selection)
    _run(validators)
    assert selected_order == submitted
