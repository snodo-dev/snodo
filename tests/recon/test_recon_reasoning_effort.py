"""Reasoning-effort propagation through recon and its model-backed commands."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import snodo.recon as recon
from snodo.recon import ReconResult


def _answer():
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content="answer", tool_calls=[]),
        finish_reason="stop",
    )])


def _configure_completion(monkeypatch, completion):
    from snodo.config import ConfigManager

    monkeypatch.setattr(
        ConfigManager, "resolve_litellm_model", staticmethod(lambda model: model)
    )
    monkeypatch.setattr(ConfigManager, "resolve_api_base", staticmethod(lambda model: None))
    monkeypatch.setattr(
        ConfigManager, "resolve_extra_headers",
        staticmethod(lambda model, task_id=None: None),
    )
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: None)
    monkeypatch.setattr(
        "litellm.utils.get_supported_openai_params",
        lambda model: ["reasoning_effort"],
    )
    monkeypatch.setattr("litellm.completion", completion)


@pytest.mark.parametrize("effort", [None, "high"])
def test_recon_request_carries_effort_only_when_set(tmp_path, monkeypatch, effort):
    requests = []

    def completion(**kwargs):
        requests.append(kwargs.copy())
        return _answer()

    _configure_completion(monkeypatch, completion)
    kwargs = {} if effort is None else {"reasoning_effort": effort}
    result = recon.call_agent(
        str(tmp_path), "test/model", "query", [], "agent", max_turns=1, **kwargs
    )

    assert result.result == "answer"
    assert len(requests) == 1
    if effort is None:
        assert "reasoning_effort" not in requests[0]
    else:
        assert requests[0]["reasoning_effort"] == effort


def test_rejected_effort_is_retried_without_the_parameter(tmp_path, monkeypatch):
    requests = []

    def completion(**kwargs):
        requests.append(kwargs.copy())
        if "reasoning_effort" in kwargs:
            error = ValueError("reasoning_effort is not supported")
            error.status_code = 400
            raise error
        return _answer()

    _configure_completion(monkeypatch, completion)
    result = recon.call_agent(
        str(tmp_path), "test/rejected", "query", [], "agent",
        max_turns=1, reasoning_effort="high",
    )

    assert result.result == "answer"
    assert requests[0]["reasoning_effort"] == "high"
    assert "reasoning_effort" not in requests[1]


def test_failover_chain_carries_effort_to_each_model(monkeypatch):
    seen = []

    def fake_call(project_root, model, query, paths, label, turns, tokens, **kwargs):
        seen.append((model, kwargs.get("reasoning_effort")))
        if model == "first":
            return ReconResult(agent=label, model=model, result="", error="provider failed")
        return ReconResult(agent=label, model=model, result="answer")

    monkeypatch.setattr(recon, "call_agent", fake_call)
    result = recon.call_agent_chain(
        ".", ["first", "second"], "query", [], "agent", reasoning_effort="max"
    )

    assert result.result == "answer"
    assert seen == [("first", "max"), ("second", "max")]


def test_legacy_model_call_still_works_when_effort_is_set(monkeypatch):
    def legacy_call(project_root, model, query, paths, label, turns, tokens):
        return ReconResult(agent=label, model=model, result="answer")

    monkeypatch.setattr(recon, "call_agent", legacy_call)
    result = recon.call_agent_chain(
        ".", ["model"], "query", [], "agent", reasoning_effort="high"
    )

    assert result.result == "answer"


def test_manager_fanout_carries_effort_to_every_agent(tmp_path, monkeypatch):
    (tmp_path / ".snodo").mkdir()
    monkeypatch.setattr(recon, "_threads", [])
    monkeypatch.setattr(recon, "resolve_agent_model", lambda model: model)
    monkeypatch.setattr(
        recon, "_audit_log_for_project",
        lambda root: SimpleNamespace(append_event=lambda *args: None),
    )
    manager = recon.ReconManager(str(tmp_path))
    monkeypatch.setattr(manager, "_append_completion_event", lambda *args: None)
    seen = []

    def fake_chain(
        project_root, models, query, paths, label, turns, tokens,
        observer=None, reasoning_effort=None,
    ):
        seen.append((models[0], reasoning_effort))
        return ReconResult(agent=label, model=models[0], result="answer")

    monkeypatch.setattr(recon, "call_agent_chain", fake_chain)
    recon_id = manager.submit(
        "query", ["./"], agents=[["first"], ["second"]], reasoning_effort="high"
    )
    manager.shutdown()

    assert sorted(seen) == [("first", "high"), ("second", "high")]
    assert len(manager.get_results(recon_id)["results"]) == 2


def test_intake_adr_analysis_forwards_effort(tmp_path, monkeypatch):
    from snodo.survey import adr_analysis

    monkeypatch.setattr(
        "snodo.config.ConfigManager.load",
        lambda self: {"llm": {"recon": {
            "models": ["first"], "reasoning_effort": "high",
        }}},
    )
    monkeypatch.setattr(recon, "resolve_agent_model", lambda model: model)
    seen = {}

    def fake_call(
        root, models, prompt, paths, label, turns, tokens, reasoning_effort=None
    ):
        seen["reasoning_effort"] = reasoning_effort
        return SimpleNamespace(result="[]", error=None)

    _, _, error = adr_analysis.analyze_adr_proposals(tmp_path, call=fake_call)

    assert error is None
    assert seen["reasoning_effort"] == "high"


def test_adr_rules_draft_call_forwards_effort(tmp_path):
    from snodo.cli.commands import adr_draft

    seen = {}

    def fake_call(
        root, models, prompt, paths, label, turns, tokens, reasoning_effort=None
    ):
        seen["reasoning_effort"] = reasoning_effort
        return SimpleNamespace(result=json.dumps(["A rule."]), error=None)

    rules = adr_draft._call_one(
        tmp_path, "model", "prompt", {
            "max_tool_turns": 40,
            "max_tokens": 16000,
            "deadline_seconds": 5,
            "reasoning_effort": "high",
        }, fake_call,
    )

    assert rules == ["A rule."]
    assert seen["reasoning_effort"] == "high"


def test_review_keeps_its_legacy_call_and_sends_no_effort(tmp_path):
    from snodo.review.ask import ask_models

    def fake_call(project_root, models, query, paths, label, turns, tokens):
        return SimpleNamespace(
            result=json.dumps({"findings": []}), error=None, usage=[], trace={},
        )

    result = ask_models(
        "Review this change.", root=tmp_path, models=["review-model"],
        call=fake_call,
        config={"llm": {"recon": {"reasoning_effort": "high"}}},
    )

    assert len(result.answered) == 1
    assert not result.failed


def test_cli_recon_forwards_effort(tmp_path, monkeypatch):
    from snodo.cli.commands import recon_cmd
    from snodo.config import ConfigManager

    submitted = {}

    class Manager:
        def __init__(self, root):
            pass

        def submit(self, query, paths, lanes, **kwargs):
            submitted.update(kwargs)
            return "recon-id"

        def shutdown(self, **kwargs):
            pass

        def get_status(self, recon_id):
            return {"results": [{
                "agent": "agent", "model": "m1", "result": "done", "usage": [],
            }]}

    monkeypatch.setattr(
        "snodo.infrastructure.paths.require_project_root", lambda: tmp_path
    )
    monkeypatch.setattr(
        ConfigManager, "load",
        lambda self: {"llm": {"recon": {
            "models": ["m1"], "reasoning_effort": "high",
        }}},
    )
    monkeypatch.setattr("snodo.recon.ReconManager", Manager)
    monkeypatch.setattr(
        "snodo.recon.resolve_recon_agents_with_notice",
        lambda **kwargs: ([["m1"]], None),
    )
    monkeypatch.setattr(
        "snodo.recon_model_selection.select_recon_model",
        lambda *args, **kwargs: {"selection": None, "choice": None},
    )
    monkeypatch.setattr(
        "snodo.recon_model_selection.record_recon_shadow", lambda *args: None
    )
    args = SimpleNamespace(
        query="query", paths=["./"], num_agents=None, models=None, model_list=None,
    )

    assert recon_cmd.recon_command(args) == 0
    assert submitted["reasoning_effort"] == "high"


def test_adr_draft_wrapper_keeps_a_legacy_chain_compatible(monkeypatch):
    from snodo.cli.commands import adr_draft

    def legacy_chain(*args):
        return SimpleNamespace(result=json.dumps(["A rule."]), error=None)

    monkeypatch.setattr(recon, "call_agent_chain", legacy_chain)
    result = adr_draft._recon_call(
        ".", ["model"], "prompt", ["./"], "label", 1, 100,
        reasoning_effort="high",
    )

    assert result.result == json.dumps(["A rule."])
