"""Reasoning effort reaches direct LiteLLM requests without changing defaults."""

import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from litellm.exceptions import BadRequestError

from snodo.coders import LiteLLMAdapter


def _response(content, tool_calls=None):
    return SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content, tool_calls=tool_calls),
                finish_reason="stop",
            )
        ],
        usage=None,
    )


def _submit_response():
    tool_call = SimpleNamespace(
        id="submit",
        function=SimpleNamespace(
            name="submit_files",
            arguments=json.dumps(
                {
                    "files": [
                        {
                            "path": "src/main.py",
                            "content": "print('done')",
                            "action": "write",
                        }
                    ]
                }
            ),
        ),
    )
    return _response(None, [tool_call])


def test_direct_coder_sends_reasoning_effort():
    completion = Mock(return_value=_response("[]"))
    coder = LiteLLMAdapter(model="reasoning-effort-test/o3", reasoning_effort="high")
    coder._completion_fn = completion

    with patch(
        "snodo.coders.litellm.request_parameters",
        return_value={"reasoning_effort": "high"},
    ) as request_parameters:
        assert coder._call_llm("prompt") == "[]"

    request_parameters.assert_called_once_with(
        completion.call_args.kwargs["model"], "high"
    )
    assert completion.call_args.kwargs["reasoning_effort"] == "high"


def test_direct_coder_without_reasoning_effort_leaves_request_untouched():
    completion = Mock(return_value=_response("[]"))
    coder = LiteLLMAdapter(model="reasoning-effort-test/o3")
    coder._completion_fn = completion

    with patch("snodo.coders.litellm.request_parameters") as request_parameters:
        assert coder._call_llm("prompt") == "[]"

    request_parameters.assert_not_called()
    assert "reasoning_effort" not in completion.call_args.kwargs


def test_direct_coder_retries_without_rejected_reasoning_effort():
    rejection = BadRequestError(
        message=(
            "Unsupported parameter: 'reasoning_effort' is not supported "
            "with this model"
        ),
        model="reasoning-effort-test/o3",
        llm_provider="openai",
        response=None,
    )
    completion = Mock(side_effect=[rejection, _response("[]")])
    coder = LiteLLMAdapter(model="reasoning-effort-test/o3", reasoning_effort="high")
    coder._completion_fn = completion

    with patch(
        "snodo.coders.litellm.request_parameters",
        return_value={"reasoning_effort": "high"},
    ):
        assert coder._call_llm("prompt") == "[]"

    assert completion.call_count == 2
    assert completion.call_args_list[0].kwargs["reasoning_effort"] == "high"
    assert "reasoning_effort" not in completion.call_args_list[1].kwargs


def test_every_tool_loop_request_sends_reasoning_effort(tmp_path):
    workspace = Mock()
    workspace.project_root = str(tmp_path)
    completion = Mock(side_effect=[_submit_response(), _response("Done")])
    coder = LiteLLMAdapter(
        model="reasoning-effort-test/o3",
        workspace_mcp=workspace,
        reasoning_effort="high",
    )
    coder._completion_fn = completion

    with (
        patch(
            "snodo.coders.litellm.request_parameters",
            return_value={"reasoning_effort": "high"},
        ) as request_parameters,
        patch.object(coder, "build_coder_report"),
        patch.object(coder, "_emit_audit_event"),
        patch.object(coder, "_emit_turn_telemetry"),
    ):
        result = coder._call_llm_with_tools("prompt")

    assert json.loads(result)[0]["path"] == "src/main.py"
    assert completion.call_count == 2
    assert request_parameters.call_count == 2
    for call in completion.call_args_list:
        assert call.kwargs["reasoning_effort"] == "high"
