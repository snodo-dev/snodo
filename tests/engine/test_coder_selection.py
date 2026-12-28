import sys
import types
from types import SimpleNamespace

import pytest

from snodo.coder_model_selection import select_coder_model, select_coder_model_with_source


class Candidates:
    def __init__(self, names=("alpha", "beta"), notes=None):
        self.names = list(names)
        self.notes = notes or {}

    def model_names(self):
        return self.names

    def model_notes(self):
        return self.notes


def policy(monkeypatch, *, applies=("coder",), scorer="off"):
    result = SimpleNamespace(
        selector="jev", objective="quality", applied_to=applies, scorer=scorer
    )
    monkeypatch.setattr(
        "snodo.model_selection_config.resolve_model_selection",
        lambda _root: (result, None),
    )
    return result


def chooser(monkeypatch, function):
    module = types.ModuleType("snodo_validator_tool_jev.selector")
    module.choose_model = function
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", module)


def choice(model="beta", decided_by="jev", probability=0.71):
    return SimpleNamespace(model=model, decided_by=decided_by, probability=probability)


def test_selects_candidate_and_reports_progress(tmp_path, monkeypatch):
    policy(monkeypatch)
    chooser(monkeypatch, lambda *_args, **_kwargs: choice())
    messages = []
    result = select_coder_model(tmp_path, "task", Candidates(), "alpha", progress=messages.append)
    assert result == "beta"
    assert messages == ["model selected beta (decided_by=jev, p=0.71)"]


def test_explicit_model_wins_without_chooser(tmp_path, monkeypatch):
    chooser(monkeypatch, lambda *_args, **_kwargs: pytest.fail("chooser called"))
    assert select_coder_model(tmp_path, "task", Candidates(), "alpha", "custom") == "custom"


def test_single_candidate_skips_selection(tmp_path, monkeypatch):
    policy(monkeypatch)
    chooser(monkeypatch, lambda *_args, **_kwargs: pytest.fail("chooser called"))
    assert select_coder_model(tmp_path, "task", Candidates(("alpha",)), "alpha") == "alpha"


def test_policy_without_coder_skips_selection(tmp_path, monkeypatch):
    policy(monkeypatch, applies=("recon",))
    chooser(monkeypatch, lambda *_args, **_kwargs: pytest.fail("chooser called"))
    assert select_coder_model(tmp_path, "task", Candidates(), "alpha") == "alpha"


@pytest.mark.parametrize("answer", [None, "default"])
def test_chooser_failure_or_default_warns_once(tmp_path, monkeypatch, capsys, answer):
    policy(monkeypatch)

    def choose(*_args, **_kwargs):
        if answer is None:
            raise RuntimeError("unavailable")
        return choice(decided_by=answer)

    chooser(monkeypatch, choose)
    assert select_coder_model(tmp_path, "task", Candidates(), "alpha") == "alpha"
    assert capsys.readouterr().err.count("Jev model selection could not decide; using the configured coder model.") == 1


def test_outside_candidate_falls_back_with_warning(tmp_path, monkeypatch, capsys):
    policy(monkeypatch)
    chooser(monkeypatch, lambda *_args, **_kwargs: choice("other"))
    assert select_coder_model(tmp_path, "task", Candidates(), "alpha") == "alpha"
    assert capsys.readouterr().err.count("Jev model selection could not decide; using the configured coder model.") == 1


def test_unreadable_policy_falls_back(tmp_path, monkeypatch):
    monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda *_: (_ for _ in ()).throw(OSError()))
    assert select_coder_model(tmp_path, "task", Candidates(), "alpha") == "alpha"


@pytest.mark.parametrize("scorer,expected", [("shadow", 1), ("off", 0)])
def test_shadow_recording_is_policy_controlled(tmp_path, monkeypatch, scorer, expected):
    policy(monkeypatch, scorer=scorer)
    chooser(monkeypatch, lambda *_args, **_kwargs: choice())
    calls = []
    shadow = types.ModuleType("snodo.infrastructure.coder_model_shadow")
    shadow.read_coder_history = lambda *_args: []
    shadow.record_coder_shadow = lambda *args: calls.append(args)
    monkeypatch.setitem(sys.modules, shadow.__name__, shadow)
    assert select_coder_model(tmp_path, "task", Candidates(), "alpha") == "beta"
    assert len(calls) == expected


@pytest.mark.parametrize("failure", ["read", "write"])
def test_shadow_errors_do_not_change_model(tmp_path, monkeypatch, failure):
    policy(monkeypatch, scorer="shadow")
    chooser(monkeypatch, lambda *_args, **_kwargs: choice())
    shadow = types.ModuleType("snodo.infrastructure.coder_model_shadow")
    shadow.read_coder_history = lambda *_args: (_ for _ in ()).throw(OSError()) if failure == "read" else []
    shadow.record_coder_shadow = lambda *_args: (_ for _ in ()).throw(OSError())
    monkeypatch.setitem(sys.modules, shadow.__name__, shadow)
    assert select_coder_model(tmp_path, "task", Candidates(), "alpha") == "beta"


def test_notes_and_catalog_descriptions_reach_chooser(tmp_path, monkeypatch):
    policy(monkeypatch)
    config = Candidates(notes={"alpha": "note alpha"})
    catalog = types.ModuleType("snodo.infrastructure.model_catalog")
    catalog.describe = lambda model: f"catalog {model}"
    monkeypatch.setitem(sys.modules, catalog.__name__, catalog)
    received = {}

    def choose(_candidates, _objective, _task, *, descriptions):
        received.update(descriptions)
        return choice()

    chooser(monkeypatch, choose)
    assert select_coder_model(tmp_path, "task", config, "alpha") == "beta"
    assert received == {"alpha": "note alpha", "beta": "catalog beta"}


def test_shadow_records_distribution_confidence_and_task_text_length(tmp_path, monkeypatch):
    policy(monkeypatch, scorer="shadow")
    probabilities = {"beta": 0.71, "alpha": 0.29}
    chooser(monkeypatch, lambda *_args, **_kwargs: SimpleNamespace(
        model="beta", decided_by="jev", probability=0.71,
        probabilities=probabilities, confidence=0.88,
    ))
    calls = []
    shadow = types.ModuleType("snodo.infrastructure.coder_model_shadow")
    shadow.read_coder_history = lambda *_args: []
    shadow.record_coder_shadow = lambda *args: calls.append(args)
    monkeypatch.setitem(sys.modules, shadow.__name__, shadow)
    select_coder_model(tmp_path, "task text", Candidates(), "alpha")
    assert calls[0][8:] == (probabilities, 0.88, len("task text"))


def test_coder_progress_shows_runner_up(tmp_path, monkeypatch):
    policy(monkeypatch)
    chooser(monkeypatch, lambda *_args, **_kwargs: SimpleNamespace(
        model="beta", decided_by="jev", probability=0.71,
        probabilities={"beta": 0.71, "alpha": 0.29},
    ))
    messages = []
    select_coder_model(tmp_path, "task", Candidates(), "alpha", progress=messages.append)
    assert messages == ["model selected beta (decided_by=jev, p=0.71, runner_up=alpha (p=0.29))"]



def test_source_is_jev_even_when_jev_picks_default(tmp_path, monkeypatch):
    policy(monkeypatch)
    chooser(monkeypatch, lambda *_args, **_kwargs: choice("alpha"))
    assert select_coder_model_with_source(tmp_path, "task", Candidates(), "alpha") == ("alpha", "jev")


def test_source_is_jev_for_other_candidate(tmp_path, monkeypatch):
    policy(monkeypatch)
    chooser(monkeypatch, lambda *_args, **_kwargs: choice("beta"))
    assert select_coder_model_with_source(tmp_path, "task", Candidates(), "alpha") == ("beta", "jev")


def test_undecided_source_is_default_and_warns(tmp_path, monkeypatch, capsys):
    policy(monkeypatch)
    chooser(monkeypatch, lambda *_args, **_kwargs: choice(decided_by="default"))
    assert select_coder_model_with_source(tmp_path, "task", Candidates(), "alpha") == ("alpha", "default")
    assert "Jev model selection could not decide" in capsys.readouterr().err


@pytest.mark.parametrize("applies", [None, ("recon",)])
def test_disabled_or_unapplied_source_is_default(tmp_path, monkeypatch, applies):
    if applies is not None:
        policy(monkeypatch, applies=applies)
    else:
        monkeypatch.setattr("snodo.model_selection_config.resolve_model_selection", lambda _root: (None, "off"))
    assert select_coder_model_with_source(tmp_path, "task", Candidates(), "alpha") == ("alpha", "default")


def test_fewer_than_two_candidates_source_is_default(tmp_path, monkeypatch):
    policy(monkeypatch)
    assert select_coder_model_with_source(tmp_path, "task", Candidates(("alpha",)), "alpha") == ("alpha", "default")


def test_select_coder_model_keeps_model_only_return_value(tmp_path, monkeypatch):
    policy(monkeypatch)
    chooser(monkeypatch, lambda *_args, **_kwargs: choice("alpha"))
    assert select_coder_model(tmp_path, "task", Candidates(), "alpha") == "alpha"


def patch_inflight(monkeypatch, *, result=None, error=None):
    module = types.ModuleType("snodo.infrastructure.inflight_load")
    calls = []

    def count(project_root, models, **kwargs):
        calls.append((project_root, list(models), kwargs))
        if error is not None:
            raise error
        return result

    module.count_inflight_by_model = count
    monkeypatch.setitem(sys.modules, module.__name__, module)
    return calls


def test_load_hint_leads_notes_and_catalog_descriptions(tmp_path, monkeypatch):
    policy(monkeypatch)
    config = Candidates(notes={"alpha": "note alpha"})
    catalog = types.ModuleType("snodo.infrastructure.model_catalog")
    catalog.describe = lambda model: f"catalog {model}"
    monkeypatch.setitem(sys.modules, catalog.__name__, catalog)
    patch_inflight(monkeypatch, result={"alpha": 3, "beta": 1})
    received = {}

    def choose(candidates, _objective, _task, *, descriptions):
        received["candidates"] = list(candidates)
        received["descriptions"] = dict(descriptions)
        return choice()

    chooser(monkeypatch, choose)
    assert select_coder_model(tmp_path, "task", config, "alpha") == "beta"
    assert received["descriptions"] == {
        "alpha": "Now: 3 calls in flight. note alpha",
        "beta": "Now: 1 call in flight. catalog beta",
    }
    assert received["candidates"] == ["alpha", "beta"]


@pytest.mark.parametrize("outcome", [None, "raise"])
def test_load_hint_none_or_failure_keeps_descriptions(tmp_path, monkeypatch, outcome):
    policy(monkeypatch)
    config = Candidates(notes={"alpha": "note alpha"})
    catalog = types.ModuleType("snodo.infrastructure.model_catalog")
    catalog.describe = lambda model: f"catalog {model}"
    monkeypatch.setitem(sys.modules, catalog.__name__, catalog)
    if outcome == "raise":
        patch_inflight(monkeypatch, error=RuntimeError("unavailable"))
    else:
        patch_inflight(monkeypatch, result=None)
    received = {}

    def choose(candidates, _objective, _task, *, descriptions):
        received["candidates"] = list(candidates)
        received["descriptions"] = dict(descriptions)
        return choice()

    chooser(monkeypatch, choose)
    assert select_coder_model(tmp_path, "task", config, "alpha") == "beta"
    assert received["descriptions"] == {"alpha": "note alpha", "beta": "catalog beta"}
    assert received["candidates"] == ["alpha", "beta"]


def test_explicit_model_does_not_count_inflight(tmp_path, monkeypatch):
    calls = patch_inflight(monkeypatch, result={"alpha": 1, "beta": 1})
    chooser(monkeypatch, lambda *_args, **_kwargs: pytest.fail("chooser called"))
    assert select_coder_model(tmp_path, "task", Candidates(), "alpha", "custom") == "custom"
    assert calls == []


@pytest.mark.parametrize("applies", [None, ("recon",)])
def test_selection_off_does_not_count_inflight(tmp_path, monkeypatch, applies):
    if applies is not None:
        policy(monkeypatch, applies=applies)
    else:
        monkeypatch.setattr(
            "snodo.model_selection_config.resolve_model_selection",
            lambda _root: (None, "off"),
        )
    calls = patch_inflight(monkeypatch, result={"alpha": 1, "beta": 1})
    chooser(monkeypatch, lambda *_args, **_kwargs: pytest.fail("chooser called"))
    assert select_coder_model_with_source(tmp_path, "task", Candidates(), "alpha") == (
        "alpha",
        "default",
    )
    assert calls == []


def test_configured_selection_model_is_passed_only_when_set(tmp_path, monkeypatch):
    seen = []
    def choose(*_args, **kwargs):
        seen.append(dict(kwargs))
        return choice()
    chooser(monkeypatch, choose)
    policy(monkeypatch)
    assert select_coder_model(tmp_path, "task", Candidates(), "alpha") == "beta"
    assert "provider_model" not in seen[0]
    seen.clear()
    policy(monkeypatch).model = "ocgo/jev-1.16"
    assert select_coder_model(tmp_path, "task", Candidates(), "alpha") == "beta"
    assert seen[0]["provider_model"] == "ocgo/jev-1.16"
