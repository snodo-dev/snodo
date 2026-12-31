"""Quoted criteria are complete; decision files are opened only when relevant."""

from unittest.mock import MagicMock

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task
from snodo.validators.context import ValidatorContext
from snodo.validators.llm_validator import LLMValidator
from snodo.validators.plugin_tool_support import NOT_APPLICABLE_INSTRUCTION


POINTS = (
    "A criterion that quotes a decision or a rule is complete as it stands; "
    "the file named after it is only its source.",
    "Open such a file only when the ticket touches the subject of the "
    "criterion and the quote alone does not settle the question.",
    "Open files because the ticket concerns them, not because a criterion names them.",
)


def _validator():
    spec = Validator(
        validator_id="adr",
        validator_type="architecture",
        evaluation_phase="post_execute",
        criteria=[
            "Use a single-use token stored in sqlite "
            "(from docs/decisions/016-token-single-use-sqlite-store.md)"
        ],
        tools=["read_file"],
    )
    return LLMValidator(spec, MagicMock())


def _prompts():
    validator = _validator()
    task = Task(id="t1", spec="Limit the number of review steps.")
    context = ValidatorContext(
        task=task,
        completion_fn=validator._completion_fn,
        model="gpt-4",
        phase="post_execute",
    )
    return (
        validator._build_prompt(task),
        validator._build_tool_loop_prompt(context, {"read_file"}),
    )


def test_both_prompts_state_the_three_points_once():
    for prompt in _prompts():
        for point in POINTS:
            assert prompt.count(point) == 1


def test_both_prompts_keep_not_applicable_and_uncheckable_sentences():
    for prompt in _prompts():
        assert prompt.count(NOT_APPLICABLE_INSTRUCTION) == 1
        lowered = prompt.lower()
        assert "not applicable" in lowered
        assert "applies but cannot be checked" in lowered
        assert "never passed silently" in lowered
