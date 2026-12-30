"""Behavior checks for recon agents that only announce their final answer."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest


@pytest.fixture
def project_with_snodo(tmp_path):
    (tmp_path / ".snodo").mkdir()
    return str(tmp_path)


def _response(content="", tool_calls=None, finish_reason="stop"):
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish_reason)]
    )


def _reading_response(narration, path="a.py"):
    tool_call = SimpleNamespace(
        id=f"call_{path}",
        function=SimpleNamespace(name="read_file", arguments='{"path": "%s"}' % path),
    )
    return _response(narration, [tool_call], finish_reason="tool_calls")


def test_announcement_followed_by_answer_returns_the_answer(project_with_snodo):
    from snodo.recon import call_agent

    announcement = "I have gathered enough context. Let me write the final answer."
    answer = "The worker dispatches tasks to validators in bounded turns."
    responses = [
        _reading_response("Let me look at the worker."),
        _response(announcement),
        _response(answer),
    ]

    with patch("snodo.recon._execute_recon_read", return_value="source"), \
         patch("litellm.completion", side_effect=responses) as completion:
        result = call_agent(
            project_with_snodo, "test/model", "What does the worker do?",
            ["./"], "agent", max_turns=4,
        )

    assert result.result == answer
    assert result.error is None
    assert completion.call_count == 3
    forced = completion.call_args_list[2].kwargs
    assert forced["tools"][0]["function"]["name"] == "submit_answer"
    assert forced["tool_choice"]["function"]["name"] == "submit_answer"


def test_announcement_with_no_usable_answer_fails_over_to_next_model(project_with_snodo):
    from snodo.recon import call_agent_chain

    announcement = "Let me write the final answer."
    responses = [
        _reading_response("Let me check the module."),
        _response(announcement),
        _response(),  # The one forced-answer request gives nothing usable.
        _reading_response("Let me check the module."),
        _response("The function is used by the worker."),
    ]

    with patch("snodo.recon._execute_recon_read", return_value="source"), \
         patch("litellm.completion", side_effect=responses) as completion:
        result = call_agent_chain(
            project_with_snodo, ["bad/model", "good/model"],
            "Where is the function used?", ["./"], "agent", max_turns=4,
        )

    assert completion.call_count == 5
    assert result.error is None
    assert result.model == "good/model"
    assert result.result == "The function is used by the worker."
    assert [attempt.model for attempt in result.attempts] == ["bad/model", "good/model"]
    assert "announced an answer and gave none" in result.attempts[0].error
    assert result.attempts[1].error is None


def test_long_final_text_is_kept_without_extra_request(project_with_snodo):
    from snodo.recon import call_agent

    long_answer = ("The module defines the recon dispatch contract. " * 110).strip()
    assert len(long_answer) > 5000
    responses = [
        _reading_response("Let me read the module."),
        _response(long_answer),
    ]

    with patch("snodo.recon._execute_recon_read", return_value="source"), \
         patch("litellm.completion", side_effect=responses) as completion:
        result = call_agent(
            project_with_snodo, "test/model", "What is in this module?",
            ["./"], "agent", max_turns=4,
        )

    assert completion.call_count == 2
    assert result.result == long_answer
    assert result.error is None
    assert result.trace["ended"] == "prose"


def test_short_real_answer_is_kept_without_extra_request(project_with_snodo):
    from snodo.recon import call_agent

    answer = "No, the function is not used anywhere."
    responses = [
        _reading_response("Let me search the call sites."),
        _response(answer),
    ]

    with patch("snodo.recon._execute_recon_read", return_value="source"), \
         patch("litellm.completion", side_effect=responses) as completion:
        result = call_agent(
            project_with_snodo, "test/model", "Is the function used?",
            ["./"], "agent", max_turns=4,
        )

    assert completion.call_count == 2
    assert result.result == answer
    assert result.error is None
    assert result.trace["ended"] == "prose"
