"""Per-validator Jev model selection tests."""

import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task
from snodo.validators.runner import run_validators
from snodo_validator_tool_jev.selector import sample_choice


DEFAULT = "configured/default"
CANDIDATES = [DEFAULT, "candidate/a", "candidate/b"]


def _config(models=None):
    values = models if models is not None else CANDIDATES
    return SimpleNamespace(
        max_tokens=100, max_tool_turns=2,
        model_names=lambda: values, model_notes=lambda: {},
    )


def _policy(applied_to=("validators",), selector="jev", evidence_window_hours=3,
            temperature=0, min_share=0, scorer=None):
    policy = SimpleNamespace(
        selector=selector, applied_to=applied_to, objective="quality",
        evidence_window_hours=evidence_window_hours,
        temperature=temperature, min_share=min_share,
    )
    if scorer is not None:
        policy.scorer = scorer
    return policy


def _install(monkeypatch, chooser, policy=None, sampler=None):
    module = ModuleType("snodo_validator_tool_jev.selector")
    module.choose_model = chooser
    if sampler is not None:
        module.sample_choice = sampler
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", module)
    resolved = policy if policy is not None else _policy()
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (resolved, None))


def _run(validators, config=None, completion=None, progress=None, **kwargs):
    contexts = []
    def dispatch(v, ctx, reg):
        contexts.append((v.validator_id, ctx.model, ctx.completion_fn))
        from snodo.core.interfaces import ValidatorResult
        return ValidatorResult(validator_id=v.validator_id, severity="pass", justification="ok")
    run_validators(
        MagicMock(), validators, Task(id="task", spec="task spec", root_spec="root spec"),
        completion_fn=completion, default_model=DEFAULT, validator_config=config or _config(),
        dispatch_fn=dispatch, progress_cb=progress, **kwargs,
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


def test_notes_preferred_and_catalog_descriptions_used(monkeypatch, tmp_path):
    received = {}
    def chooser(candidates, objective, text, descriptions=None):
        received.update(descriptions)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    _install(monkeypatch, chooser)
    config = _config()
    config.model_notes = lambda: {DEFAULT: "configured note"}
    monkeypatch.setattr("snodo.infrastructure.model_catalog.describe", lambda model: f"catalog {model}")
    _run(
        [Validator(validator_id="a", validator_type="x")],
        config=config,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
    )
    prefix = "No calls in the last 3h (all checks). "
    assert received == {
        DEFAULT: prefix + "configured note",
        "candidate/a": prefix + "catalog candidate/a",
        "candidate/b": prefix + "catalog candidate/b",
    }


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

@pytest.mark.parametrize("probability, expected", [(0.7123, "p=0.71"), (None, "decided_by=jev)")])
def test_selected_progress_shows_probability_when_available(monkeypatch, probability, expected):
    _install(monkeypatch, lambda candidates, objective, text, descriptions=None: SimpleNamespace(
        model="candidate/a", decided_by="jev", probability=probability,
    ))
    progress = []
    _run([Validator(validator_id="a", validator_type="x")], progress=progress.append)
    assert any(expected in line for line in progress)


def test_shadow_records_each_eligible_choice_once_per_pass(monkeypatch):
    _install(monkeypatch, lambda candidates, objective, text, descriptions=None: SimpleNamespace(
        model="candidate/a", decided_by="jev", probability=0.7,
    ))
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (_policy(), None))
    from snodo.infrastructure import validator_model_shadow as shadow
    reads, records = [], []
    monkeypatch.setattr(shadow, "read_validator_history", lambda root, candidates: reads.append((root, candidates)) or ["history"])
    monkeypatch.setattr(shadow, "record_validator_shadow", lambda *args: records.append(args))
    validators = [Validator(validator_id=x, validator_type="x") for x in ("a", "b")]
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (SimpleNamespace(**vars(_policy()), scorer="shadow"), None))
    _run(validators)
    assert len(reads) == 1
    assert len(records) == 2
    assert all(call[1] == "task" and call[3] == "quality" for call in records)
    assert all(call[4] == CANDIDATES and call[5:8] == ("candidate/a", "jev", 0.7) for call in records)
    assert all(call[8] == ["history"] for call in records)


def test_shadow_off_and_ineligible_validators_are_not_recorded(monkeypatch):
    _install(monkeypatch, lambda candidates, objective, text, descriptions=None: SimpleNamespace(
        model="candidate/a", decided_by="jev", probability=0.6,
    ))
    from snodo.infrastructure import validator_model_shadow as shadow
    records = []
    monkeypatch.setattr(shadow, "read_validator_history", lambda *args: [])
    monkeypatch.setattr(shadow, "record_validator_shadow", lambda *args: records.append(args))
    validators = [Validator(validator_id="pinned", validator_type="x", model="pinned/model"), Validator(validator_id="eligible", validator_type="x")]
    issuer = MagicMock()
    issuer.find_set_model_overrides.return_value = [{"scope": "validator:overridden", "proposed_model": "override/model"}]
    validators.append(Validator(validator_id="overridden", validator_type="x"))
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (SimpleNamespace(selector="jev", applied_to=["validators"], objective="quality", scorer="shadow"), None))
    _run(validators, authorized_decisions=["decision"], decision_issuer=issuer)
    assert [r[2] for r in records] == ["eligible"]

    records.clear()
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (SimpleNamespace(selector="jev", applied_to=["validators"], objective="quality", scorer="off"), None))
    _run([Validator(validator_id="off", validator_type="x")])
    assert records == []


def test_shadow_recorder_failure_does_not_change_selection(monkeypatch):
    _install(monkeypatch, lambda candidates, objective, text, descriptions=None: SimpleNamespace(
        model="candidate/a", decided_by="jev", probability=0.6,
    ))
    from snodo.infrastructure import validator_model_shadow as shadow
    monkeypatch.setattr(shadow, "read_validator_history", lambda *args: [])
    def fail(*args):
        raise RuntimeError("recording unavailable")
    monkeypatch.setattr(shadow, "record_validator_shadow", fail)
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (SimpleNamespace(selector="jev", applied_to=["validators"], objective="quality", scorer="shadow"), None))
    contexts = _run([Validator(validator_id="a", validator_type="x")])
    assert contexts[0][1] == "candidate/a"


def test_shadow_records_distribution_confidence_and_task_text_length(monkeypatch):
    probabilities = {"candidate/a": 0.52, "candidate/b": 0.31, DEFAULT: 0.17}
    _install(monkeypatch, lambda *args, **kwargs: SimpleNamespace(
        model="candidate/a", decided_by="jev", probability=0.52,
        probabilities=probabilities, confidence=0.81,
    ))
    from snodo.infrastructure import validator_model_shadow as shadow
    records = []
    monkeypatch.setattr(shadow, "read_validator_history", lambda *args: [])
    monkeypatch.setattr(shadow, "record_validator_shadow", lambda *args: records.append(args))
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda root: (SimpleNamespace(**vars(_policy()), scorer="shadow"), None))
    _run([Validator(validator_id="a", validator_type="x", criteria=["criterion"])])
    assert records[0][9:] == (probabilities, 0.81, len("root spec\n\nValidator criteria (a):\ncriterion"))


def test_selected_progress_shows_runner_up(monkeypatch):
    probabilities = {"candidate/a": 0.52, "candidate/b": 0.31, DEFAULT: 0.17}
    _install(monkeypatch, lambda *args, **kwargs: SimpleNamespace(
        model="candidate/a", decided_by="jev", probability=0.52,
        probabilities=probabilities,
    ))
    progress = []
    _run([Validator(validator_id="a", validator_type="x")], progress=progress.append)
    assert any("p=0.52, runner_up=candidate/b (p=0.31)" in line for line in progress)


def _capture_descriptions(monkeypatch, validators, config=None, **kwargs):
    seen = {}
    def chooser(candidates, objective, text, descriptions=None):
        vid = text.split("Validator criteria (", 1)[1].split(")", 1)[0]
        seen[vid] = dict(descriptions)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    _install(monkeypatch, chooser)
    _run(validators, config=config, **kwargs)
    return seen


def test_evidence_sentence_leads_description_and_keeps_note_within_limit(
    monkeypatch, tmp_path,
):
    from snodo.infrastructure.model_history import RecentModelStats

    long_note = "n" * 700
    config = _config()
    config.model_notes = lambda: {DEFAULT: long_note}
    monkeypatch.setattr("snodo.infrastructure.model_catalog.describe", lambda model: f"catalog {model}")
    history = [
        RecentModelStats(DEFAULT, 4, 2.0, 120.0, 1, 0.25),
        RecentModelStats("candidate/a", 0, None, None, 0, 0.0),
        RecentModelStats("candidate/b", 1, 5.0, 40.0, 0, 0.0),
    ]
    monkeypatch.setattr(
        "snodo.infrastructure.model_evidence.recent_validator_evidence",
        lambda usage, models, hours, now: {None: {item.model: item for item in history}},
    )
    seen = _capture_descriptions(
        monkeypatch,
        [Validator(validator_id="a", validator_type="x")],
        config=config,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
    )
    descriptions = seen["a"]
    sentence = "Last 3h (all checks): 4 calls, avg 2.0 s, about 120 output tokens, 25% errors."
    assert descriptions[DEFAULT].startswith(sentence + " ")
    assert len(descriptions[DEFAULT]) <= 500
    assert descriptions[DEFAULT][len(sentence) + 1:] == long_note[:500 - len(sentence) - 1]
    assert descriptions["candidate/a"] == "No calls in the last 3h (all checks). catalog candidate/a"
    assert descriptions["candidate/b"] == (
        "Last 3h (all checks): 1 call, avg 5.0 s, about 40 output tokens, 0% errors. "
        "catalog candidate/b"
    )
    assert list(descriptions) == CANDIDATES


def _validate_event(results):
    from datetime import UTC, datetime

    return {
        "event_type": "validate",
        "timestamp": datetime.now(UTC).isoformat(),
        "data": {
            "phase": "pre",
            "validators_invoked": sorted({r["validator_id"] for r in results}),
            "results": results,
        },
    }


def test_verdict_shares_need_ten_verdicts_and_use_selected_validator(
    monkeypatch, tmp_path,
):
    from snodo.infrastructure.model_history import RecentModelStats

    history = [
        RecentModelStats(DEFAULT, 5, 1.0, 100.0, 0, 0.0),
        RecentModelStats("candidate/a", 0, None, None, 0, 0.0),
        RecentModelStats("candidate/b", 0, None, None, 0, 0.0),
    ]
    monkeypatch.setattr(
        "snodo.infrastructure.model_evidence.recent_validator_evidence",
        lambda usage, models, hours, now: {None: {item.model: item for item in history}},
    )
    events = [
        _validate_event([
            {"validator_id": "alpha", "severity": "warn", "model": DEFAULT}
            for _ in range(6)
        ] + [
            {"validator_id": "alpha", "severity": "pass", "model": DEFAULT}
            for _ in range(6)
        ]),
        _validate_event([
            {"validator_id": "beta", "severity": "blocker", "model": DEFAULT}
            for _ in range(12)
        ]),
        _validate_event([
            {"validator_id": "nine", "severity": "warn", "model": DEFAULT}
            for _ in range(9)
        ]),
    ]
    audit_log = SimpleNamespace(iter_history=lambda: iter(events))
    validators = [
        Validator(validator_id=vid, validator_type="x")
        for vid in ("alpha", "beta", "nine")
    ]
    seen = _capture_descriptions(
        monkeypatch, validators,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
        audit_log=audit_log,
    )
    alpha = seen["alpha"][DEFAULT]
    beta = seen["beta"][DEFAULT]
    nine = seen["nine"][DEFAULT]
    assert "50% warn and 0% block over 12 verdicts" in alpha
    assert "0% warn and 100% block over 12 verdicts" in beta
    assert "13 verdicts" not in nine
    assert "warn" not in nine
    assert "block" not in nine


def test_evidence_window_zero_leaves_descriptions_as_before(monkeypatch, tmp_path):
    config = _config()
    config.model_notes = lambda: {DEFAULT: "configured note"}
    monkeypatch.setattr("snodo.infrastructure.model_catalog.describe", lambda model: f"catalog {model}")

    def unexpected(*args, **kwargs):
        raise AssertionError("evidence window zero must not read history")

    monkeypatch.setattr("snodo.infrastructure.model_history._collect_job_usage", unexpected)
    seen = {}
    def chooser(candidates, objective, text, descriptions=None):
        seen["descriptions"] = dict(descriptions)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    _install(monkeypatch, chooser, policy=_policy(evidence_window_hours=0))
    contexts = _run(
        [Validator(validator_id="a", validator_type="x")],
        config=config,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
    )
    assert contexts[0][1] == "candidate/a"
    assert seen["descriptions"] == {
        DEFAULT: "configured note",
        "candidate/a": "catalog candidate/a",
        "candidate/b": "catalog candidate/b",
    }


def test_unreadable_history_leaves_descriptions_and_selection_runs(
    monkeypatch, tmp_path,
):
    config = _config()
    config.model_notes = lambda: {DEFAULT: "configured note"}
    monkeypatch.setattr("snodo.infrastructure.model_catalog.describe", lambda model: f"catalog {model}")

    def fail(*args, **kwargs):
        raise OSError("history unavailable")

    monkeypatch.setattr("snodo.infrastructure.model_history._collect_job_usage", fail)
    seen = {}
    def chooser(candidates, objective, text, descriptions=None):
        seen["descriptions"] = dict(descriptions)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    _install(monkeypatch, chooser)
    contexts = _run(
        [Validator(validator_id="a", validator_type="x")],
        config=config,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
    )
    assert contexts[0][1] == "candidate/a"
    assert seen["descriptions"] == {
        DEFAULT: "configured note",
        "candidate/a": "catalog candidate/a",
        "candidate/b": "catalog candidate/b",
    }


def test_unreadable_audit_preserves_call_evidence_and_selection_runs(
    monkeypatch, tmp_path,
):
    from snodo.infrastructure.model_history import RecentModelStats

    config = _config()
    config.model_notes = lambda: {DEFAULT: "configured note"}
    monkeypatch.setattr("snodo.infrastructure.model_catalog.describe", lambda model: f"catalog {model}")
    history = [RecentModelStats(model, 0, None, None, 0, 0.0) for model in CANDIDATES]
    monkeypatch.setattr(
        "snodo.infrastructure.model_evidence.recent_validator_evidence",
        lambda usage, models, hours, now: {None: {item.model: item for item in history}},
    )
    class BrokenAudit:
        def iter_history(self):
            raise OSError("audit unavailable")
    seen = _capture_descriptions(
        monkeypatch,
        [Validator(validator_id="a", validator_type="x")],
        config=config,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
        audit_log=BrokenAudit(),
    )
    assert seen["a"] == {
        DEFAULT: "No calls in the last 3h (all checks). configured note",
        "candidate/a": "No calls in the last 3h (all checks). catalog candidate/a",
        "candidate/b": "No calls in the last 3h (all checks). catalog candidate/b",
    }


def test_history_and_audit_are_read_once_per_pass_for_several_validators(
    monkeypatch, tmp_path,
):
    from snodo.infrastructure.model_history import RecentModelStats

    history = [RecentModelStats(model, 0, None, None, 0, 0.0) for model in CANDIDATES]
    history_calls = []
    def fake_history(usage, models, hours, now):
        history_calls.append((hours, tuple(models)))
        return {None: {item.model: item for item in history}}
    monkeypatch.setattr("snodo.infrastructure.model_evidence.recent_validator_evidence", fake_history)

    audit_calls = []
    def fake_audit(log_path):
        audit_calls.append(log_path)
        return iter([])
    monkeypatch.setattr("snodo.infrastructure.audit.iter_audit_history", fake_audit)
    validators = [Validator(validator_id=f"v{i}", validator_type="x") for i in range(4)]
    seen = _capture_descriptions(
        monkeypatch, validators,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
    )
    assert len(history_calls) == 1
    assert len(audit_calls) == 1
    assert set(seen) == {"v0", "v1", "v2", "v3"}


def test_project_without_history_gets_no_calls_sentence(monkeypatch, tmp_path):
    config = _config()
    config.model_notes = lambda: {}
    monkeypatch.setattr("snodo.infrastructure.model_catalog.describe", lambda model: f"catalog {model}")
    seen = _capture_descriptions(
        monkeypatch,
        [Validator(validator_id="a", validator_type="x")],
        config=config,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
    )
    assert seen["a"] == {
        model: f"No calls in the last 3h (all checks). catalog {model}" for model in CANDIDATES
    }

def test_load_hint_leads_descriptions_ahead_of_evidence_for_every_validator(
    monkeypatch, tmp_path,
):
    from snodo.infrastructure.model_history import RecentModelStats

    config = _config()
    config.model_notes = lambda: {DEFAULT: "configured note"}
    monkeypatch.setattr("snodo.infrastructure.model_catalog.describe", lambda model: f"catalog {model}")
    history = [
        RecentModelStats(DEFAULT, 2, 1.0, 50.0, 0, 0.0),
        RecentModelStats("candidate/a", 1, 1.0, 50.0, 0, 0.0),
        RecentModelStats("candidate/b", 0, None, None, 0, 0.0),
    ]
    monkeypatch.setattr(
        "snodo.infrastructure.model_evidence.recent_validator_evidence",
        lambda usage, models, hours, now: {None: {item.model: item for item in history}},
    )
    count_calls = []
    def fake_count(root, models, **kwargs):
        count_calls.append((root, tuple(models)))
        return {DEFAULT: 2, "candidate/a": 1, "candidate/b": 0}
    monkeypatch.setattr(
        "snodo.infrastructure.inflight_load.count_inflight_by_model", fake_count,
    )
    seen = {}
    candidates_seen = []
    def chooser(candidates, objective, text, descriptions=None):
        candidates_seen.append(list(candidates))
        vid = text.split("Validator criteria (", 1)[1].split(")", 1)[0]
        seen[vid] = dict(descriptions)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    _install(monkeypatch, chooser)
    _run(
        [
            Validator(validator_id="a", validator_type="x"),
            Validator(validator_id="b", validator_type="x"),
        ],
        config=config,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
    )
    expected = {
        DEFAULT: (
            "Now: 2 calls in flight. Last 3h (all checks): 2 calls, avg 1.0 s, "
            "about 50 output tokens, 0% errors. configured note"
        ),
        "candidate/a": (
            "Now: 1 call in flight. Last 3h (all checks): 1 call, avg 1.0 s, "
            "about 50 output tokens, 0% errors. catalog candidate/a"
        ),
        "candidate/b": (
            "Now: no calls in flight. No calls in the last 3h (all checks). "
            "catalog candidate/b"
        ),
    }
    assert set(seen) == {"a", "b"}
    assert all(descriptions == expected for descriptions in seen.values())
    assert candidates_seen == [CANDIDATES, CANDIDATES]
    assert count_calls == [(str(tmp_path), tuple(CANDIDATES))]


def test_load_hint_appears_when_evidence_window_zero(monkeypatch, tmp_path):
    config = _config()
    config.model_notes = lambda: {DEFAULT: "configured note"}
    monkeypatch.setattr("snodo.infrastructure.model_catalog.describe", lambda model: f"catalog {model}")
    def unexpected(*args, **kwargs):
        raise AssertionError("evidence window zero must not read history")
    monkeypatch.setattr("snodo.infrastructure.model_history._collect_job_usage", unexpected)
    monkeypatch.setattr(
        "snodo.infrastructure.inflight_load.count_inflight_by_model",
        lambda root, models, **kwargs: {
            DEFAULT: 2, "candidate/a": 1, "candidate/b": 0,
        },
    )
    seen = {}
    def chooser(candidates, objective, text, descriptions=None):
        seen["descriptions"] = dict(descriptions)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    _install(monkeypatch, chooser, policy=_policy(evidence_window_hours=0))
    contexts = _run(
        [Validator(validator_id="a", validator_type="x")],
        config=config,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
    )
    assert contexts[0][1] == "candidate/a"
    assert seen["descriptions"] == {
        DEFAULT: "Now: 2 calls in flight. configured note",
        "candidate/a": "Now: 1 call in flight. catalog candidate/a",
        "candidate/b": "Now: no calls in flight. catalog candidate/b",
    }


@pytest.mark.parametrize("failure", ["none", "raise"])
def test_load_counter_failure_leaves_descriptions_unchanged(
    monkeypatch, tmp_path, failure,
):
    config = _config()
    config.model_notes = lambda: {DEFAULT: "configured note"}
    monkeypatch.setattr("snodo.infrastructure.model_catalog.describe", lambda model: f"catalog {model}")
    if failure == "none":
        monkeypatch.setattr(
            "snodo.infrastructure.inflight_load.count_inflight_by_model",
            lambda root, models, **kwargs: None,
        )
    else:
        def fail(*args, **kwargs):
            raise OSError("counter unavailable")
        monkeypatch.setattr(
            "snodo.infrastructure.inflight_load.count_inflight_by_model", fail,
        )
    seen = {}
    candidates_seen = []
    def chooser(candidates, objective, text, descriptions=None):
        candidates_seen.append(list(candidates))
        seen["descriptions"] = dict(descriptions)
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    _install(monkeypatch, chooser)
    contexts = _run(
        [Validator(validator_id="a", validator_type="x")],
        config=config,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
    )
    assert contexts[0][1] == "candidate/a"
    assert seen["descriptions"] == {
        DEFAULT: "No calls in the last 3h (all checks). configured note",
        "candidate/a": "No calls in the last 3h (all checks). catalog candidate/a",
        "candidate/b": "No calls in the last 3h (all checks). catalog candidate/b",
    }
    assert candidates_seen == [CANDIDATES]


class _FixedRng:
    def __init__(self, *draws):
        self._draws = list(draws) or [0.0]
        self.calls = 0

    def random(self):
        self.calls += 1
        if len(self._draws) > 1:
            return self._draws.pop(0)
        return self._draws[0]


def _choice(model, probabilities, *, probability=None, decided_by="jev"):
    if probability is None:
        probability = probabilities.get(model) if probabilities else None
    return SimpleNamespace(
        model=model, decided_by=decided_by, probability=probability,
        probabilities=probabilities, confidence=None,
    )


def test_temperature_zero_keeps_pick_line_and_shadow_record(monkeypatch):
    probabilities = {"candidate/a": 0.52, "candidate/b": 0.31, DEFAULT: 0.17}
    _install(monkeypatch, lambda *args, **kwargs: _choice(
        "candidate/a", probabilities, probability=0.52,
    ), policy=_policy(temperature=0, min_share=0.4, scorer="shadow"))
    monkeypatch.setattr(
        "snodo.validators.runner.random.Random",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("no RNG at temperature 0")),
    )
    from snodo.infrastructure import validator_model_shadow as shadow
    records = []
    monkeypatch.setattr(shadow, "read_validator_history", lambda *args: [])
    monkeypatch.setattr(shadow, "record_validator_shadow", lambda *args, **kwargs: records.append((args, kwargs)))
    progress = []
    contexts = _run([Validator(validator_id="a", validator_type="x")], progress=progress.append)
    assert contexts[0][1] == "candidate/a"
    assert [line for line in progress if "model selected" in line] == [
        "    a: model selected candidate/a (decided_by=jev, p=0.52, "
        "runner_up=candidate/b (p=0.31))"
    ]
    assert records == [(
        (str(Path.cwd()), "task", "a", "quality", CANDIDATES, "candidate/a",
         "jev", 0.52, [], probabilities, None, len("root spec\n\nValidator criteria (a):\n")),
        {},
    )]


def test_temperature_above_zero_uses_sampled_model_with_fixed_generator(monkeypatch):
    probabilities = {"candidate/a": 0.5, "candidate/b": 0.5}
    _install(
        monkeypatch,
        lambda *args, **kwargs: _choice("candidate/a", probabilities, probability=0.5),
        policy=_policy(temperature=1.0),
        sampler=sample_choice,
    )
    rng = _FixedRng(0.75)
    created = []
    def make_rng():
        created.append(1)
        return rng
    monkeypatch.setattr("snodo.validators.runner.random.Random", make_rng)
    progress = []
    contexts = _run(
        [Validator(validator_id="a", validator_type="x"), Validator(validator_id="b", validator_type="x")],
        progress=progress.append,
    )
    assert len(created) == 1
    assert rng.calls == 2
    assert [model for _, model, _ in contexts] == ["candidate/b", "candidate/b"]
    assert all("model selected candidate/b (decided_by=jev, sampled=true, p=0.50" in line
               for line in progress if "model selected" in line)


def test_default_decided_choice_is_not_sampled(monkeypatch):
    probabilities = {"candidate/a": 0.1, "candidate/b": 0.9}
    sampled_calls = []
    def sampler(choice, candidates, temperature, floors, rng):
        sampled_calls.append(choice.decided_by)
        return sample_choice(choice, candidates, temperature, floors, rng)
    _install(
        monkeypatch,
        lambda *args, **kwargs: _choice(
            "candidate/a", probabilities, decided_by="default",
        ),
        policy=_policy(temperature=1.0, scorer="shadow"),
        sampler=sampler,
    )
    monkeypatch.setattr("snodo.validators.runner.random.Random", _FixedRng)
    from snodo.infrastructure import validator_model_shadow as shadow
    records = []
    monkeypatch.setattr(shadow, "read_validator_history", lambda *args: [])
    monkeypatch.setattr(shadow, "record_validator_shadow", lambda *args, **kwargs: records.append((args, kwargs)))
    progress = []
    contexts = _run([Validator(validator_id="a", validator_type="x")], progress=progress.append)
    assert sampled_calls == ["default"]
    assert contexts[0][1] == DEFAULT
    assert not any("sampled=true" in line for line in progress)
    assert records[0][1]["sampled"] is False
    assert records[0][1]["temperature"] == 1.0
    assert records[0][1]["jev_argmax"] == "candidate/b"


def test_min_share_floors_only_thin_candidates_from_existing_history(monkeypatch, tmp_path):
    from snodo.infrastructure.model_history import RecentModelStats
    history = [
        RecentModelStats(DEFAULT, 10, 1.0, 100.0, 0, 0.0),
        RecentModelStats("candidate/a", 9, 1.0, 100.0, 0, 0.0),
        RecentModelStats("candidate/b", 0, None, None, 0, 0.0),
    ]
    history_calls = []
    def fake_history(usage, models, hours, now):
        history_calls.append((hours, tuple(models)))
        return {None: {item.model: item for item in history}}
    monkeypatch.setattr("snodo.infrastructure.model_evidence.recent_validator_evidence", fake_history)
    monkeypatch.setattr("snodo.infrastructure.audit.iter_audit_history", lambda path: iter([]))
    seen_floors = []
    def sampler(choice, candidates, temperature, floors, rng):
        seen_floors.append(dict(floors))
        return sample_choice(choice, candidates, temperature, floors, rng)
    _install(
        monkeypatch,
        lambda *args, **kwargs: _choice(
            "candidate/a", {"candidate/a": 0.8, "candidate/b": 0.2}, probability=0.8,
        ),
        policy=_policy(temperature=1.0, min_share=0.3),
        sampler=sampler,
    )
    monkeypatch.setattr("snodo.validators.runner.random.Random", _FixedRng)
    validators = [Validator(validator_id=f"v{i}", validator_type="x") for i in range(3)]
    _run(
        validators,
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
    )
    assert len(history_calls) == 1
    assert seen_floors == [{"candidate/a": 0.3, "candidate/b": 0.3}] * 3


@pytest.mark.parametrize("unavailable", ["off", "unreadable"])
def test_no_floors_when_history_unavailable(monkeypatch, tmp_path, unavailable):
    if unavailable == "off":
        policy = _policy(temperature=1.0, min_share=0.3, evidence_window_hours=0)
    else:
        policy = _policy(temperature=1.0, min_share=0.3)
        def fail(*args, **kwargs):
            raise OSError("history unavailable")
        monkeypatch.setattr("snodo.infrastructure.model_history._collect_job_usage", fail)
    seen_floors = []
    def sampler(choice, candidates, temperature, floors, rng):
        seen_floors.append(dict(floors))
        return sample_choice(choice, candidates, temperature, floors, rng)
    _install(
        monkeypatch,
        lambda *args, **kwargs: _choice(
            "candidate/a", {"candidate/a": 0.6, "candidate/b": 0.4}, probability=0.6,
        ),
        policy=policy,
        sampler=sampler,
    )
    monkeypatch.setattr("snodo.validators.runner.random.Random", _FixedRng)
    _run(
        [Validator(validator_id="a", validator_type="x")],
        workspace_mcp=SimpleNamespace(project_root=tmp_path),
    )
    assert seen_floors == [{}]


def test_sampled_progress_line_and_shadow_fields(monkeypatch):
    probabilities = {"candidate/a": 0.6, "candidate/b": 0.4}
    _install(
        monkeypatch,
        lambda *args, **kwargs: _choice(
            "candidate/a", probabilities, probability=0.6,
        ),
        policy=_policy(temperature=1.0, scorer="shadow"),
        sampler=sample_choice,
    )
    monkeypatch.setattr("snodo.validators.runner.random.Random", lambda: _FixedRng(0.95))
    from snodo.infrastructure import validator_model_shadow as shadow
    records = []
    monkeypatch.setattr(shadow, "read_validator_history", lambda *args: [])
    monkeypatch.setattr(shadow, "record_validator_shadow", lambda *args, **kwargs: records.append((args, kwargs)))
    progress = []
    contexts = _run([Validator(validator_id="a", validator_type="x")], progress=progress.append)
    assert contexts[0][1] == "candidate/b"
    line = next(line for line in progress if "model selected" in line)
    assert "model selected candidate/b" in line
    assert "sampled=true" in line
    assert "p=0.40" in line
    args, kwargs = records[0]
    assert args[5] == "candidate/b"
    assert args[6] == "jev"
    assert args[7] == 0.4
    assert kwargs == {"sampled": True, "temperature": 1.0, "jev_argmax": "candidate/a"}


def test_sampled_model_is_always_a_candidate(monkeypatch):
    probabilities = {"candidate/a": 0.4, "candidate/b": 0.3, "outside/model": 0.3}
    _install(
        monkeypatch,
        lambda *args, **kwargs: _choice(
            "candidate/a", probabilities, probability=0.4,
        ),
        policy=_policy(temperature=1.0),
        sampler=sample_choice,
    )
    rng = _FixedRng(0.0, 0.45, 0.99)
    monkeypatch.setattr("snodo.validators.runner.random.Random", lambda: rng)
    validators = [Validator(validator_id=str(i), validator_type="x") for i in range(3)]
    contexts = _run(validators)
    models = [model for _, model, _ in contexts]
    assert len(models) == 3
    assert all(model in CANDIDATES for model in models)
    assert "outside/model" not in models



def test_configured_selection_model_is_passed_only_when_set(monkeypatch):
    seen = []
    def chooser(candidates, objective, text, **kwargs):
        seen.append(dict(kwargs))
        return SimpleNamespace(model="candidate/a", decided_by="jev")
    policy = _policy(evidence_window_hours=0)
    _install(monkeypatch, chooser, policy=policy)
    _run([Validator(validator_id="a", validator_type="x")])
    assert "provider_model" not in seen[0]
    seen.clear()
    policy.model = "ocgo/jev-1.16"
    _run([Validator(validator_id="a", validator_type="x")])
    assert seen[0]["provider_model"] == "ocgo/jev-1.16"


def test_check_specific_history_and_sparse_fallback_read_once(monkeypatch, tmp_path):
    import time
    now = time.time()
    def entry(vid, model, n, duration, output, success=True):
        return (f"validator:{vid}", model, success, duration, None, output,
                ("task", str(n), None, None), now)
    usage = [entry("alpha", DEFAULT, i, 1000, 100) for i in range(3)]
    usage += [entry("beta", DEFAULT, i, 6000, 300, False) for i in range(3)]
    usage += [entry("alpha", "candidate/a", i, 2000, 50) for i in range(2)]
    usage += [entry("beta", "candidate/a", i, 4000, 150) for i in range(3)]
    usage += [entry("beta", "candidate/b", i, 8000, 200) for i in range(3)]
    reads = []
    monkeypatch.setattr("snodo.infrastructure.model_history._collect_job_usage",
                        lambda root: reads.append(root) or [usage])
    monkeypatch.setattr("snodo.infrastructure.audit.iter_audit_history", lambda path: iter([]))
    seen = _capture_descriptions(monkeypatch, [
        Validator(validator_id="alpha", validator_type="x"),
        Validator(validator_id="beta", validator_type="x"),
    ], workspace_mcp=SimpleNamespace(project_root=tmp_path))
    assert len(reads) == 1
    assert "3 checks, avg 1 s per check in 1 calls, about 100 output tokens per check, 0% call errors" in seen["alpha"][DEFAULT]
    assert "3 checks, avg 6 s per check in 1 calls, about 300 output tokens per check, 100% call errors" in seen["beta"][DEFAULT]
    assert "(all checks), 5 checks" in seen["alpha"]["candidate/a"]
    assert "(all checks), 3 checks" in seen["alpha"]["candidate/b"]
    assert "(all checks)" not in seen["beta"]["candidate/b"]


def test_malformed_history_numbers_do_not_stop_selection(monkeypatch, tmp_path):
    import time
    usage = [("validator:a", DEFAULT, True, "bad", None, 10,
              ("task", "check", None, None), time.time())]
    monkeypatch.setattr("snodo.infrastructure.model_history._collect_job_usage", lambda root: [usage])
    selected = []
    _install(monkeypatch, lambda *args, **kwargs: selected.append(True) or
             SimpleNamespace(model="candidate/a", decided_by="jev"))
    contexts = _run([Validator(validator_id="a", validator_type="x")],
                    workspace_mcp=SimpleNamespace(project_root=tmp_path))
    assert selected and contexts[0][1] == "candidate/a"


def test_snapshot_aggregation_matches_recent_history(monkeypatch, tmp_path):
    from snodo.infrastructure.model_evidence import recent_validator_evidence
    from snodo.infrastructure.model_history import get_recent_model_history

    now = 1_700_000_000.0
    ids = ("task", "check", None, None)
    usage = [[
        ("validator:a", "default", True, 1000, None, 10, ids, now - 1),
        ("validator:a", "default", False, 2000, None, 20, ids, now - 2),
        ("validator:b", "default", True, 3000, None, 30, ids, now - 3),
        ("validator:b", "default", True, None, None, None, ids, now - 20000),
    ]]
    monkeypatch.setattr("snodo.infrastructure.model_history._collect_job_usage", lambda root: usage)
    snapshot = recent_validator_evidence(usage, [DEFAULT], 3, now)
    for validator in (None, "a", "b"):
        expected = get_recent_model_history(tmp_path, 3, [DEFAULT], validator, now)
        assert list(snapshot[validator].values()) == expected
