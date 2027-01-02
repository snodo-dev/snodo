"""Stand-in-model tests for the post-test ticket review validator."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task, ValidatorResult
from snodo.validators.change import ChangeContext
from snodo.validators.context import ValidatorContext
from snodo.validators.registry import _default_registry
from snodo.validators.review_check import ReviewValidator
from snodo.validators.runner import dispatch_validator, run_validators
from snodo.validators.verdict_cache import VerdictCache


CHANGE = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"


@pytest.fixture(autouse=True)
def _plain_completions(monkeypatch):
    monkeypatch.setattr(
        "snodo.validators.llm_validator.supports_response_schema", lambda _model: False
    )


def _response(content=None, tool_calls=None):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content, tool_calls=tool_calls or []),
                finish_reason="tool_calls" if tool_calls else "stop",
            )
        ]
    )


def _answer(missing=None, findings=None):
    return json.dumps({"missing": missing or [], "findings": findings or []})


def _validator(tools=None):
    return Validator(
        validator_id="review",
        validator_type="review",
        evaluation_phase="post_execute",
        severity_cap="blocker",
        tools=tools or [],
        criteria=[],
    )


def _context(
    completion,
    tmp_path,
    *,
    depth=0,
    spec="ROOT TICKET",
    root_spec=None,
    change=CHANGE,
    tools=None,
    cache=None,
    git=None,
):
    return ValidatorContext(
        task=Task(
            id="ticket",
            spec=spec,
            root_spec=root_spec,
            depth=depth,
            prior_failures=[{"error": "old failure"}] if depth else [],
        ),
        completion_fn=completion,
        workspace_mcp=MagicMock(project_root=str(tmp_path)),
        git_mcp=git,
        phase="post_execute",
        base_ref="base" if git is not None else None,
        change_context=ChangeContext(label="base..HEAD", diff=change),
        artifacts=["a.py"],
        max_tool_turns=3,
        verdict_cache=cache,
    )


def test_missing_part_blocks_in_first_and_later_rounds(tmp_path):
    completion = MagicMock(
        side_effect=[
            _response(_answer([{"part": "documentation", "where": "docs/"}])),
            _response(_answer([{"part": "documentation", "where": "docs/"}])),
        ]
    )
    validator = ReviewValidator(_validator())
    first = validator.evaluate(_context(completion, tmp_path))
    later = validator.evaluate(
        _context(completion, tmp_path, depth=1, spec="ROOT TICKET\nold failure")
    )

    assert first.severity == "blocker"
    assert later.severity == "blocker"
    assert "## Missing from the ticket" in later.justification
    assert "documentation" in later.justification
    assert "Part 2" not in completion.call_args.kwargs["messages"][0]["content"]


def test_first_round_finding_does_not_block_later_round_without_code_change(tmp_path):
    completion = MagicMock(
        side_effect=[
            _response(
                _answer(
                    findings=[
                        {"file": "a.py", "line": 2, "wrong": "bad", "effect": "harm"}
                    ]
                )
            ),
            _response(_answer()),
        ]
    )
    validator = ReviewValidator(_validator())
    first = validator.evaluate(_context(completion, tmp_path))
    later = validator.evaluate(
        _context(completion, tmp_path, depth=1, spec="ROOT TICKET\nold failure")
    )

    assert first.severity == "blocker"
    assert "Please look at this" in first.justification
    assert "Fix what is true" in first.justification
    assert later.severity == "pass"
    assert completion.call_count == 2


def test_missing_promised_file_blocks_even_when_model_omits_it(tmp_path):
    completion = MagicMock(return_value=_response(_answer()))
    validator = ReviewValidator(_validator())
    context = _context(completion, tmp_path, spec="Create promised.py")
    context.task = Task(id="ticket", spec="Create promised.py")

    result = validator.evaluate(context)

    assert result.severity == "blocker"
    assert "promised.py" in result.justification


def test_failed_test_does_not_call_review_model():
    quality = Validator(
        validator_id="quality",
        validator_type="quality",
        evaluation_phase="post_execute",
        criteria=["tests"],
    )
    review = _validator()
    protocol = MagicMock()
    protocol.get_mode.return_value = MagicMock(tools=[], transitions={}, validators=[])
    completion = MagicMock()

    def dispatch(validator, _context, _registry):
        if validator.validator_type == "quality":
            return ValidatorResult(
                validator_id="quality",
                severity="blocker",
                justification="tests failed",
            )
        raise AssertionError("review must not be dispatched")

    results, _ = run_validators(
        protocol=protocol,
        validators=[quality, review],
        task=Task(id="ticket", spec="ROOT TICKET"),
        phase="post_execute",
        completion_fn=completion,
        validator_config=MagicMock(max_tokens=100, max_tool_turns=3),
        workspace_mcp=MagicMock(),
        git_mcp=None,
        dispatch_fn=dispatch,
    )

    assert results[1].severity == "pass" and results[1].skipped
    assert results[0].severity == "blocker"
    completion.assert_not_called()


def test_unusable_answer_uses_acceptance_fallback(tmp_path):
    completion = MagicMock(return_value=_response("not a JSON answer"))
    result = ReviewValidator(_validator()).evaluate(_context(completion, tmp_path))

    assert result.severity == "warn"
    assert "Could not parse LLM response" in result.justification


def test_review_and_acceptance_can_be_in_one_protocol(tmp_path):
    acceptance = Validator(
        validator_id="acceptance",
        validator_type="acceptance",
        evaluation_phase="post_execute",
        criteria=["meets criteria"],
    )
    review = _validator()
    quality = Validator(
        validator_id="quality",
        validator_type="quality",
        evaluation_phase="post_execute",
        criteria=["tests"],
    )
    protocol = MagicMock()
    protocol.get_mode.return_value = MagicMock(tools=[], transitions={}, validators=[])

    def completion(**kwargs):
        prompt = kwargs["messages"][0]["content"]
        if "acceptance validator" in prompt:
            return _response('{"severity":"pass","justification":"met"}')
        return _response(_answer([{"part": "missing documentation"}]))

    def dispatch(validator, context, registry):
        if validator.validator_type == "quality":
            return ValidatorResult(
                validator_id="quality", severity="pass", justification="ok"
            )
        return dispatch_validator(validator, context, registry)

    results, _ = run_validators(
        protocol=protocol,
        validators=[quality, acceptance, review],
        task=Task(id="ticket", spec="ROOT TICKET"),
        phase="post_execute",
        completion_fn=completion,
        validator_config=MagicMock(max_tokens=100, max_tool_turns=3),
        workspace_mcp=MagicMock(project_root=str(tmp_path)),
        git_mcp=None,
        dispatch_fn=dispatch,
    )

    assert [result.severity for result in results] == ["pass", "pass", "blocker"]


def test_later_round_asks_again_but_identical_first_round_reuses(tmp_path):
    class Git:
        project_root = str(tmp_path)
        repo = None

        def get_head_sha(self):
            return "head"

        def read_diff(self):
            return CHANGE

        def get_status(self):
            return ""

        def diff_between_refs(self, _left, _right):
            return CHANGE

        def changed_paths_between_refs(self, _left, _right):
            return ["a.py"]

    completion = MagicMock(side_effect=lambda **_kwargs: _response(_answer()))
    cache = VerdictCache(tmp_path / "verdicts.json")
    validator = _validator(tools=["read_file"])
    context = _context(completion, tmp_path, cache=cache, git=Git())
    try:
        first = dispatch_validator(validator, context, _default_registry)
        repeated = dispatch_validator(validator, context, _default_registry)
        context.task = Task(
            id="ticket",
            spec="ROOT TICKET\nold failure",
            root_spec="ROOT TICKET",
            depth=1,
            prior_failures=[{"error": "old failure"}],
        )
        later = dispatch_validator(validator, context, _default_registry)
    finally:
        cache.close()

    assert not first.reused
    assert repeated.reused
    assert not later.reused
    assert completion.call_count == 2


def test_repair_round_prompt_uses_root_ticket_not_coder_text(tmp_path):
    completion = MagicMock(return_value=_response(_answer()))
    context = _context(
        completion,
        tmp_path,
        depth=1,
        spec="ROOT TICKET\nEarlier failure: fix this",
        root_spec="ROOT TICKET",
    )

    ReviewValidator(_validator()).evaluate(context)

    prompt = completion.call_args.kwargs["messages"][0]["content"]
    assert "ROOT TICKET" in prompt
    assert "Earlier failure: fix this" not in prompt


def test_no_change_skips_fault_review(tmp_path):
    completion = MagicMock(
        return_value=_response(_answer(findings=[{"wrong": "fault"}]))
    )
    result = ReviewValidator(_validator()).evaluate(
        _context(completion, tmp_path, change="")
    )

    prompt = completion.call_args.kwargs["messages"][0]["content"]
    assert "Part 2" not in prompt
    assert result.severity == "pass"


def test_registered_beside_acceptance():
    assert _default_registry.lookup("review") is ReviewValidator
    assert _default_registry.lookup("acceptance") is not ReviewValidator


def test_first_asked_after_failed_tests_and_only_once(tmp_path):
    finding = {"file": "a.py", "wrong": "bad", "effect": "harm"}
    completion = MagicMock(return_value=_response(_answer(findings=[finding])))
    context = _context(completion, tmp_path, depth=1, root_spec="ROOT TICKET")
    context.task.prior_failures = [{"attempt": 1, "validator_id": "quality", "severity": "blocker"}]
    validator = ReviewValidator(_validator())
    assert validator.evaluate(context).severity == "blocker"
    assert "Part 2" in completion.call_args.kwargs["messages"][0]["content"]
    context.task.depth = 2
    context.task.prior_failures.append({"attempt": 2, "validator_id": "review", "severity": "blocker"})
    assert validator.evaluate(context).severity == "pass"
    assert "Part 2" not in completion.call_args.kwargs["messages"][0]["content"]


def test_provider_failure_counts_as_asked(tmp_path):
    completion = MagicMock(return_value=_response(_answer(findings=[{"wrong": "bad"}])))
    context = _context(completion, tmp_path, depth=1, root_spec="ROOT TICKET")
    context.task.prior_failures = [{"attempt": 1, "validator_id": "review", "severity": "blocker"}]
    context.protocol = SimpleNamespace(get_validator=lambda vid: _validator() if vid == "review" else None)
    assert ReviewValidator(_validator()).evaluate(context).severity == "pass"
    assert "Part 2" not in completion.call_args.kwargs["messages"][0]["content"]


def test_test_warning_allows_review(tmp_path):
    completion = MagicMock(return_value=_response(_answer()))
    context = _context(completion, tmp_path)
    context.execution_evidence = [ValidatorResult(validator_id="quality", severity="warn", justification="no tests found")]
    result = ReviewValidator(_validator()).evaluate(context)
    assert result.severity == "pass" and not result.skipped
    completion.assert_called_once()


def test_failed_tests_in_every_round_never_yield_review_pass(tmp_path):
    completion = MagicMock()
    validator = ReviewValidator(_validator())
    for depth in range(3):
        context = _context(completion, tmp_path, depth=depth, root_spec="ROOT TICKET")
        context.execution_evidence = [ValidatorResult(validator_id="quality", severity="blocker", justification="tests failed")]
        result = validator.evaluate(context)
        assert result.skipped and result.severity == "pass"
        assert context.execution_evidence[0].severity == "blocker"
    completion.assert_not_called()


def test_runner_dispatches_review_after_warning(tmp_path):
    quality = Validator(validator_id="quality", validator_type="quality", evaluation_phase="post_execute")
    protocol = MagicMock()
    protocol.get_mode.return_value = MagicMock(tools=[], transitions={}, validators=[])
    completion = MagicMock(return_value=_response(_answer()))

    def dispatch(validator, context, registry):
        if validator.validator_type == "quality":
            return ValidatorResult(validator_id="quality", severity="warn", justification="no tests found")
        return dispatch_validator(validator, context, registry)

    results, _ = run_validators(protocol=protocol, validators=[quality, _validator()],
        task=Task(id="ticket", spec="ROOT TICKET"), phase="post_execute",
        completion_fn=completion, validator_config=MagicMock(max_tokens=100, max_tool_turns=3),
        workspace_mcp=MagicMock(project_root=str(tmp_path)), dispatch_fn=dispatch)
    assert results[0].severity == "warn"
    assert results[1].severity == "pass" and not results[1].skipped
    completion.assert_called_once()


def test_cache_subject_tracks_question_after_skipped_round(tmp_path):
    from snodo.validators.ticket_rounds import review_cache_subject
    context = _context(None, tmp_path, depth=1, root_spec="ROOT TICKET")
    context.task.prior_failures = [{"attempt": 1, "validator_id": "quality", "severity": "blocker"}]
    first = review_cache_subject(context, "tree")
    context.task.prior_failures = [{"attempt": 1, "validator_id": "review", "severity": "blocker"}]
    assert first != review_cache_subject(context, "tree")


def test_review_asks_the_fallback_model_when_the_first_one_fails(tmp_path):
    """Fallback entries are (model, completion) pairs and stay usable."""
    asked = []

    def broken(**_kwargs):
        asked.append("first")
        raise ConnectionError("connection refused")

    def working(**_kwargs):
        asked.append("second")
        return _response(_answer(findings=[{"file": "a.py", "line": 1, "wrong": "w", "effect": "e"}]))

    validator = _validator(tools=["read_file"])
    instance = ReviewValidator(validator, broken, "first/model")
    instance._alternatives = [("second/model", working)]
    instance._sleep = lambda _seconds: None

    result = instance.evaluate(_context(broken, tmp_path, tools=["read_file"]))

    assert asked[-1] == "second"
    assert not result.error
    assert result.severity == "blocker"
    assert "a.py:1" in result.justification
