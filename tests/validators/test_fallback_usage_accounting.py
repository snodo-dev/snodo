from types import SimpleNamespace

import pytest

from snodo.infrastructure.usage_tracker import UsageTracker


def test_failed_completion_usage_and_answering_model_are_recorded_once(
    tmp_path, monkeypatch,
):
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(tmp_path))
    task_id = "task_validator_fallback_usage"
    tracker = UsageTracker()

    partial_response = SimpleNamespace(
        usage=SimpleNamespace(prompt_tokens=17, completion_tokens=5),
        model="provider-a-served",
    )
    error = RuntimeError("provider interrupted after partial work")
    error.response = partial_response
    tracker.log_failure_event(
        {
            "model": "validator-a",
            "metadata": {"task_id": task_id, "role": "validator:security"},
        },
        error,
        0,
        1,
    )
    tracker.log_success_event(
        {
            "model": "validator-b",
            "metadata": {"task_id": task_id, "role": "validator:security"},
        },
        SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=23, completion_tokens=7),
            model="provider-b-served",
        ),
        1,
        2,
    )

    import json

    records = json.loads(
        (tmp_path / ".snodo" / "tasks" / task_id / "state.json").read_text()
    )["usage"]
    assert len(records) == 2
    assert [(r["model"], r["outcome"]) for r in records] == [
        ("validator-a", "error"),
        ("validator-b", "success"),
    ]
    assert [(r["input_tokens"], r["output_tokens"]) for r in records] == [
        (17, 5),
        (23, 7),
    ]


def _response(content, finish_reason=None):
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=content), finish_reason=finish_reason,
    )])


def test_empty_primary_switches_to_fallback_and_parses_verdict():
    from snodo.validators.llm_validator import LLMValidator

    switches = []
    def fallback(**kwargs):
        return _response('{"severity":"pass","justification":"ok"}')
    validator = LLMValidator(
        SimpleNamespace(validator_id="security", criteria=[]), lambda **kwargs: _response(None), model="primary",
        alternatives=[("fallback", fallback)],
        on_model_switch=lambda *args: switches.append(args),
    )

    response = validator._call_llm("judge")
    result = validator._parse_response(response)

    assert result.severity == "pass"
    assert switches == [("primary", "fallback", "empty reply")]


def test_all_empty_models_raise_named_empty_reply_fault():
    from snodo.validators.llm_provider_errors import EmptyReplyError
    from snodo.validators.llm_validator import LLMValidator

    validator = LLMValidator(
        SimpleNamespace(validator_id="security", criteria=[]), lambda **kwargs: _response(None), model="primary",
        alternatives=[("fallback", lambda **kwargs: _response(""))],
    )
    with pytest.raises(EmptyReplyError, match="model returned no text"):
        validator._call_completion_with_retry(messages=[])


def test_empty_reply_without_fallback_remains_named_fault():
    from snodo.validators.llm_provider_errors import EmptyReplyError
    from snodo.validators.llm_validator import LLMValidator

    validator = LLMValidator(SimpleNamespace(validator_id="security", criteria=[]), lambda **kwargs: _response(None), model="primary")
    with pytest.raises(EmptyReplyError, match="model returned no text"):
        validator._call_completion_with_retry(messages=[])


def test_normal_reply_does_not_switch():
    from snodo.validators.llm_validator import LLMValidator

    switches = []
    validator = LLMValidator(
        SimpleNamespace(validator_id="security", criteria=[]),
        lambda **kwargs: _response('{"severity":"pass","justification":"ok"}'),
        model="primary", alternatives=[("fallback", lambda **kwargs: _response("unused"))],
        on_model_switch=lambda *args: switches.append(args),
    )
    result = validator._parse_response(validator._call_llm("judge"))
    assert result.severity == "pass"
    assert switches == []
