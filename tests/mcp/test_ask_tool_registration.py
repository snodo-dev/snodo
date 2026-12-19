"""Registration and call-lifecycle tests for the dashboard chat ask tool."""

import asyncio
import json
import os
import subprocess

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from snodo.compiler.models import Protocol
from snodo.mcp import transport
from snodo.mcp.operator_ask import questions_dir
from snodo.mcp.server import ProtocolMCPServer
from snodo.mcp.transport import build_mcp_server

_PROTOCOL_DATA = {
    "protocol_id": "ask-test",
    "name": "Ask test",
    "version": "1.0.0",
    "modes": [
        {"mode_id": "producer", "name": "Producer", "tools": ["edit"]},
    ],
    "validators": [
        {
            "validator_id": "security",
            "validator_type": "security",
            "criteria": ["Check security"],
        },
    ],
    "disagreement_policy": "unanimous",
    "initial_mode": "producer",
}


def _server(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return ProtocolMCPServer(Protocol(**_PROTOCOL_DATA), str(tmp_path))


def _tool_names(mcp):
    return {tool.name for tool in asyncio.run(mcp.list_tools())}


async def _wait_for_question_file(root, timeout=2.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        directory = questions_dir(root)
        if directory.exists():
            for path in directory.iterdir():
                if path.name.endswith(".json") and not path.name.endswith(
                    ".answer.json"
                ):
                    return path
        await asyncio.sleep(0.005)
    raise AssertionError("question record was not written")


def _write_answer(directory, question_id, answers):
    record = {"id": question_id, "answers": answers, "declined": False}
    temp = directory / f".{question_id}.answer.tmp"
    temp.write_text(json.dumps(record), encoding="utf-8")
    os.replace(temp, directory / f"{question_id}.answer.json")


def test_ask_tool_is_absent_when_environment_variable_is_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("SNODO_CHAT_ASK", raising=False)
    mcp = build_mcp_server(_server(tmp_path))
    assert "ask" not in _tool_names(mcp)


def test_ask_tool_is_listed_with_expected_arguments_when_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_CHAT_ASK", "1")
    mcp = build_mcp_server(_server(tmp_path))
    tools = {tool.name: tool for tool in asyncio.run(mcp.list_tools())}
    assert "ask" in tools
    ask = tools["ask"]
    schema = ask.input_schema
    assert set(schema["properties"]) == {"questions", "timeout_seconds"}
    assert schema["properties"]["questions"]["type"] == "array"
    assert schema["properties"]["questions"]["items"]["type"] == "object"
    assert schema["properties"]["timeout_seconds"]["type"] == "integer"
    assert schema["properties"]["timeout_seconds"]["default"] == 1500
    assert set(schema["required"]) == {"questions"}
    description = ask.description.lower()
    assert "decision" in description
    assert "missing information" in description
    assert "two to four" in description
    assert "recommended one first" in description
    assert "several related questions" in description


def test_ask_tool_is_absent_for_other_values(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_CHAT_ASK", "0")
    mcp = build_mcp_server(_server(tmp_path))
    assert "ask" not in _tool_names(mcp)


def test_ask_returns_answer_text_written_while_the_call_waits(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_CHAT_ASK", "1")
    real_ask = transport.ask_operator

    async def fast_ask(project_root, questions, timeout=1500, poll_interval=0.5):
        return await real_ask(
            project_root, questions, timeout=timeout, poll_interval=0.01
        )

    monkeypatch.setattr(transport, "ask_operator", fast_ask)
    mcp = build_mcp_server(_server(tmp_path))
    questions = [
        {
            "question": "Pick a color?",
            "options": [{"label": "Red"}, {"label": "Blue"}],
        }
    ]

    async def scenario():
        task = asyncio.create_task(
            mcp.call_tool("ask", {"questions": questions, "timeout_seconds": 2})
        )
        path = await _wait_for_question_file(tmp_path)
        record = json.loads(path.read_text(encoding="utf-8"))
        _write_answer(questions_dir(tmp_path), record["id"], [["Blue"]])
        return await task

    result = asyncio.run(scenario())
    assert json.loads(result.content[0].text) == {"answers": [["Blue"]]}


def test_invalid_questions_become_a_tool_error(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_CHAT_ASK", "1")
    mcp = build_mcp_server(_server(tmp_path))

    with pytest.raises(ToolError, match="non-empty question string"):
        asyncio.run(mcp.call_tool("ask", {"questions": [{"question": ""}]}))
