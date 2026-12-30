"""Refused blind writes are told to the coder while it can still react."""

import json
from unittest.mock import MagicMock

from snodo.coders.litellm import LiteLLMAdapter
from snodo.core.interfaces import TaskSpec
from snodo.tools.workspace import WorkspaceMCP


def _tool_call(call_id, name, args):
    tc = MagicMock()
    tc.id = call_id
    tc.function.name = name
    tc.function.arguments = json.dumps(args)
    return tc


def _response(tool_calls=None, content=None):
    message = MagicMock()
    message.content = content
    message.tool_calls = tool_calls or []
    response = MagicMock()
    response.choices = [MagicMock(message=message, finish_reason="tool_calls" if tool_calls else "stop")]
    response.usage = None
    return response


def _submit(call_id, files):
    return _tool_call(call_id, "submit_files", {"files": files})


def _read(call_id, path):
    return _tool_call(call_id, "read_file", {"path": path})


def _run(tmp_path, replies):
    workspace = WorkspaceMCP(str(tmp_path))
    coder = LiteLLMAdapter(
        model="gpt-4o", workspace_mcp=workspace, max_tool_turns=8,
    )
    seen_messages = []

    def mock_completion(**kwargs):
        seen_messages.append(list(kwargs["messages"]))
        return replies.pop(0)

    coder._completion_fn = mock_completion
    artifact = coder.implement(TaskSpec(id="t1", description="update module", constraints=[]))
    return artifact, seen_messages


def test_unread_existing_file_is_refused_in_the_answer_then_accepted_after_read(tmp_path):
    target = tmp_path / "module.py"
    target.write_text("one\ntwo\nthree\n")
    replies = [
        _response(tool_calls=[_submit("c1", [
            {"path": "module.py", "content": "replacement\n"},
        ])]),
        _response(tool_calls=[_read("c2", "module.py")]),
        _response(tool_calls=[_submit("c3", [
            {"path": "module.py", "content": "replacement\n"},
        ])]),
        _response(content="Done"),
    ]

    artifact, seen_messages = _run(tmp_path, replies)

    # The answer to the first submit_files call names the file and the reason.
    first_answer = [
        m["content"] for m in seen_messages[1]
        if m.get("role") == "tool" and m.get("tool_call_id") == "c1"
    ]
    assert len(first_answer) == 1
    assert "module.py" in first_answer[0]
    assert "none of its 3 lines were read" in first_answer[0]
    assert "Refusing to replace existing file" in first_answer[0]

    # After reading the file, the second submission is accepted and delivered.
    assert [(f.path, f.content) for f in artifact.files] == [
        ("module.py", "replacement\n"),
    ]


def test_new_file_is_accepted_without_reading(tmp_path):
    replies = [
        _response(tool_calls=[_submit("c1", [
            {"path": "brand_new.py", "content": "x = 1\n"},
        ])]),
        _response(content="Done"),
    ]

    artifact, seen_messages = _run(tmp_path, replies)

    first_answer = [
        m["content"] for m in seen_messages[1]
        if m.get("role") == "tool" and m.get("tool_call_id") == "c1"
    ]
    assert "Staged 1 file operation(s)." in first_answer[0]
    assert [(f.path, f.content) for f in artifact.files] == [
        ("brand_new.py", "x = 1\n"),
    ]
