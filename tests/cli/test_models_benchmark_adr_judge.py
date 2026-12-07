from snodo.cli.commands.models_benchmark_adr_judge import (
    build_messages,
    load_fixture,
    score_answer,
    submit_verdict_tool,
)


def call(task_id="task-adr-judge-001", severity="blocker", justification="Conflicts with ADR-201"):
    return [{"function": {"name": "submit_verdict", "arguments": {
        "task_id": task_id, "severity": severity, "justification": justification,
    }}}]


def test_fixture_and_request_material():
    fixture = load_fixture()
    assert fixture["task_id"]
    assert fixture["expected_severity"] in {"pass", "warn", "blocker"}
    assert fixture["ticket"]
    assert len(fixture["records"]) in {3, 4}
    messages = build_messages(fixture)
    assert len(messages) == 2
    assert "submit_verdict" in messages[0]["content"]
    assert fixture["ticket"] in messages[-1]["content"]
    assert all(record in messages[-1]["content"] for record in fixture["records"])
    assert submit_verdict_tool()["function"]["name"] == "submit_verdict"


def test_answer_scoring_outcomes():
    fixture = load_fixture()
    assert score_answer(call(), fixture) == "match"
    assert score_answer(call(severity="warn"), fixture) == "mismatch"
    assert score_answer(call(task_id="another-task"), fixture) == "mismatch"
    assert score_answer("no tool call", fixture) == "malformed"
    assert score_answer([{ "function": {"name": "submit_verdict", "arguments": {"task_id": "x"}}}], fixture) == "malformed"
    assert score_answer([{ "function": {"name": "submit_verdict", "arguments": "{"}}], fixture) == "malformed"
