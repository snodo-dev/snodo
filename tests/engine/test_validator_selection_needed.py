"""Jev model selection is requested only for checks that will use a model."""

import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task, ValidatorResult
from snodo.validators.runner import run_validators


DEFAULT = "configured/default"
CANDIDATES = [DEFAULT, "candidate/a", "candidate/b"]


def _config():
    return SimpleNamespace(
        max_tokens=100, max_tool_turns=2,
        model_names=lambda: CANDIDATES, model_notes=lambda: {},
    )


def _policy(scorer="off"):
    return SimpleNamespace(
        selector="jev", applied_to=("validators",), objective="quality",
        evidence_window_hours=3, temperature=0, min_share=0, scorer=scorer,
    )


def _install(monkeypatch, policy=None):
    calls = []
    def chooser(candidates, objective, text, **kwargs):
        calls.append(text)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    module = ModuleType("snodo_validator_tool_jev.selector")
    module.choose_model = chooser
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", module)
    resolved = policy if policy is not None else _policy()
    monkeypatch.setattr(
        "snodo.model_selection_config.resolve_model_selection",
        lambda root: (resolved, None),
    )
    return calls


def _run(validators, progress=None, **kwargs):
    def dispatch(v, ctx, reg):
        return ValidatorResult(
            validator_id=v.validator_id, severity="pass", justification="ok",
        )
    results, _ = run_validators(
        MagicMock(), validators,
        Task(id="task", spec="task spec", root_spec="root spec"),
        default_model=DEFAULT, validator_config=_config(),
        dispatch_fn=dispatch, progress_cb=progress, **kwargs,
    )
    return results


def test_quality_and_acceptance_asks_once_for_acceptance(monkeypatch):
    calls = _install(monkeypatch)
    progress = []
    _run(
        [
            Validator(validator_id="quality", validator_type="quality"),
            Validator(
                validator_id="acceptance", validator_type="acceptance",
                criteria=["acceptance criterion"],
            ),
        ],
        progress=progress.append,
    )
    assert len(calls) == 1
    assert "Validator criteria (acceptance)" in calls[0]
    assert not any("quality: model selected" in line for line in progress)


def test_wave_check_with_supplied_result_is_not_chosen(monkeypatch):
    calls = _install(monkeypatch)
    progress = []
    supplied = {
        "architecture": ValidatorResult(
            validator_id="architecture", severity="pass", justification="ok",
        ),
    }
    _run(
        [
            Validator(
                validator_id="architecture", validator_type="architecture",
                criteria=["architecture criterion"], scope="wave",
            ),
        ],
        progress=progress.append, wave_results=supplied,
    )
    assert calls == []
    assert not any("model selected" in line for line in progress)


def test_wave_check_without_supplied_result_is_chosen(monkeypatch):
    calls = _install(monkeypatch)
    _run([
        Validator(
            validator_id="architecture", validator_type="architecture",
            criteria=["architecture criterion"], scope="wave",
        ),
    ])
    assert len(calls) == 1
    assert "Validator criteria (architecture)" in calls[0]


def test_quality_only_asks_nothing_and_does_not_read_history(monkeypatch):
    calls = _install(monkeypatch, _policy(scorer="shadow"))

    def unexpected(*args, **kwargs):
        raise AssertionError("history must not be read when no check is eligible")

    monkeypatch.setattr(
        "snodo.infrastructure.model_history.get_recent_model_history", unexpected,
    )
    monkeypatch.setattr(
        "snodo.infrastructure.validator_model_shadow.read_validator_history",
        unexpected,
    )
    monkeypatch.setattr(
        "snodo.infrastructure.validator_model_shadow.record_validator_shadow",
        unexpected,
    )
    monkeypatch.setattr(
        "snodo.infrastructure.audit.iter_audit_history", unexpected,
    )
    progress = []
    _run(
        [Validator(validator_id="quality", validator_type="quality")],
        progress=progress.append,
    )
    assert calls == []
    assert not any("model selected" in line for line in progress)
