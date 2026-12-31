"""Tests for asking several models the same review question at once."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace

from snodo.review.ask import ModelAnswer, ask_models


def _config(models=(), *, max_tool_turns=5, max_tokens=500, deadline_seconds=5):
    return {
        "llm": {
            "recon": {
                "models": list(models),
                "num_agents": 1,
                "max_tool_turns": max_tool_turns,
                "max_tokens": max_tokens,
                "deadline_seconds": deadline_seconds,
            }
        }
    }


def _answer(text: str, *, input_tokens: int = 10, output_tokens: int = 5):
    return SimpleNamespace(
        result=text,
        error=None,
        usage=[{"input_tokens": input_tokens, "output_tokens": output_tokens}],
        trace={},
    )


def _finding_json(file: str = "snodo/a.py", line: int = 7) -> str:
    return json.dumps(
        {
            "findings": [
                {
                    "file": file,
                    "line": line,
                    "wrong": "The guard is skipped.",
                    "effect": "A bad value reaches the store.",
                }
            ]
        }
    )


def test_three_models_answer_side_by_side_with_findings_time_and_tokens(tmp_path: Path):
    seen: list[str] = []
    lock = threading.Lock()
    barrier = threading.Barrier(3, timeout=2)

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        assert models and len(models) == 1
        assert project_root == str(tmp_path)
        assert "Review this change" in query
        assert max_turns == 12
        assert max_tokens == 500
        barrier.wait()
        with lock:
            seen.append(models[0])
        return _answer(_finding_json(file=f"snodo/{models[0]}.py"))

    result = ask_models(
        "Review this change critically.",
        root=tmp_path,
        models=["alpha", "beta", "gamma"],
        call=fake,
        config=_config(),
    )

    assert sorted(seen) == ["alpha", "beta", "gamma"]
    assert len(result) == 3
    assert len(result.answered) == 3
    assert not result.failed
    for answer in result:
        assert isinstance(answer, ModelAnswer)
        assert answer.error is None
        assert answer.ok
        assert answer.readable
        assert answer.findings[0].file == f"snodo/{answer.model}.py"
        assert answer.seconds >= 0
        assert answer.tokens == 15


def test_one_model_fails_and_two_answers_count(tmp_path: Path):
    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        model = models[0]
        if model == "broken":
            raise RuntimeError("provider returned an error")
        return _answer(_finding_json())

    result = ask_models(
        "Review this change.",
        root=tmp_path,
        models=["one", "broken", "three"],
        call=fake,
        config=_config(),
    )

    assert result.model_names == ("one", "broken", "three")
    assert len(result.answered) == 2
    assert len(result.failed) == 1
    failed = result.by_model("broken")
    assert failed is not None
    assert failed.error == "provider returned an error"
    assert failed.findings == []
    assert result.by_model("one").error is None
    assert result.by_model("three").error is None


def test_model_that_runs_out_of_time_is_reported_while_another_answers(tmp_path: Path):
    release = threading.Event()

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        if models[0] == "slow":
            release.wait(5)
            return _answer(_finding_json())
        return _answer(_finding_json())

    try:
        result = ask_models(
            "Review this change.",
            root=tmp_path,
            models=["slow", "quick"],
            call=fake,
            config=_config(),
            deadline_seconds=0.05,
        )
    finally:
        release.set()

    slow = result.by_model("slow")
    quick = result.by_model("quick")
    assert slow is not None and quick is not None
    assert "timed out" in slow.error.lower()
    assert slow.seconds <= 0.2
    assert quick.error is None
    assert len(result.answered) == 1
    assert [answer.model for answer in result.failed] == ["slow"]


def test_when_all_models_fail_the_result_says_no_model_answered(tmp_path: Path):
    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        if models[0] == "noisy":
            raise ValueError("first failure")
        return SimpleNamespace(result="", error="empty result", usage=[], trace={})

    result = ask_models(
        "Review this change.",
        root=tmp_path,
        models=["noisy", "empty"],
        call=fake,
        config=_config(),
    )

    assert result.all_failed
    assert not result.has_answers
    assert result.answered == ()
    assert len(result.failed) == 2
    assert "no model answered" in result.message.lower()
    assert result.error == "No model answered."
    assert result.to_dict()["all_failed"] is True


def test_models_come_from_the_first_three_recon_settings(tmp_path: Path):
    asked: list[str] = []

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        asked.append(models[0])
        return _answer(_finding_json())

    result = ask_models(
        "Review this change.",
        root=tmp_path,
        call=fake,
        config=_config(["first", "second", "third", "fourth"]),
    )

    assert asked == ["first", "second", "third"]
    assert result.model_names == ("first", "second", "third")


def test_explicit_models_are_used_instead_of_settings(tmp_path: Path):
    asked: list[str] = []

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        asked.append(models[0])
        return _answer(_finding_json())

    ask_models(
        "Review this change.",
        root=tmp_path,
        models=["chosen"],
        call=fake,
        config=_config(["first", "second", "third"]),
    )

    assert asked == ["chosen"]


def test_repository_without_snodo_gets_no_new_file(tmp_path: Path):
    (tmp_path / "code.py").write_text("x = 1\n")

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        return _answer(_finding_json())

    before = sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*"))
    ask_models("Review this change.", root=tmp_path, models=["m"], call=fake, config=_config())
    after = sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*"))

    assert before == after
    assert not (tmp_path / ".snodo").exists()


def test_key_from_environment_is_taken_out_of_every_text(tmp_path: Path, monkeypatch):
    secret = "sk-env-secret-value-123456789"
    monkeypatch.setenv("OPENAI_API_KEY", secret)

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        if models[0] == "failing":
            raise RuntimeError(f"request failed with {secret}")
        if models[0] == "unreadable":
            return _answer(f"the key is {secret} in this unreadable answer")
        return _answer(
            json.dumps(
                {
                    "findings": [
                        {
                            "file": "snodo/a.py",
                            "line": 3,
                            "wrong": f"The key {secret} is hard-coded.",
                            "effect": f"Anyone can read {secret}.",
                        }
                    ]
                }
            )
        )

    result = ask_models(
        "Review this change.",
        root=tmp_path,
        models=["readable", "unreadable", "failing"],
        call=fake,
        config=_config(),
    )

    rendered = json.dumps(result.to_dict())
    assert secret not in rendered
    assert secret not in str(result.answers)
    readable = result.by_model("readable")
    assert secret not in readable.text
    assert secret not in readable.findings[0].wrong
    assert secret not in readable.findings[0].effect
    assert "[redacted]" in readable.findings[0].wrong
    unreadable = result.by_model("unreadable")
    assert unreadable.unreadable
    assert secret not in unreadable.text
    failing = result.by_model("failing")
    assert secret not in failing.error
    assert "[redacted]" in failing.error


def test_answer_that_cannot_be_read_keeps_its_text(tmp_path: Path):
    broken = '{"findings": [{"file": "snodo/a.py", '

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        return _answer(broken)

    result = ask_models(
        "Review this change.",
        root=tmp_path,
        models=["m"],
        call=fake,
        config=_config(),
    )

    answer = result.by_model("m")
    assert answer.error is None
    assert answer.ok
    assert answer.readable is False
    assert answer.unreadable_text == broken
    assert answer.findings == []

def test_review_step_limit_stays_twelve_for_recon_settings_of_40_and_5(tmp_path: Path):
    for configured in (40, 5):
        seen: list[int] = []

        def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
            seen.append(max_turns)
            return _answer(_finding_json())

        ask_models(
            "Review this change.",
            root=tmp_path,
            models=["m"],
            call=fake,
            config=_config(max_tool_turns=configured),
        )

        assert seen == [12]


def test_model_that_wants_to_read_on_at_the_limit_gives_its_answer(
    tmp_path: Path, monkeypatch
):
    from unittest.mock import patch

    from snodo.config import ConfigManager

    monkeypatch.setattr(
        ConfigManager, "resolve_litellm_model", staticmethod(lambda model: model)
    )
    monkeypatch.setattr(
        ConfigManager, "resolve_api_base", staticmethod(lambda model: None)
    )
    monkeypatch.setattr(
        ConfigManager,
        "resolve_extra_headers",
        staticmethod(lambda model, task_id=None: None),
    )
    monkeypatch.setattr(ConfigManager, "get_key_for_model", lambda self, model: None)

    answer_json = _finding_json(file="snodo/a.py", line=7)

    def reading(index: int):
        tool_call = SimpleNamespace(
            id=f"call_{index}",
            function=SimpleNamespace(
                name="read_file",
                arguments=json.dumps({"path": f"file_{index}.py"}),
            ),
        )
        message = SimpleNamespace(content="", tool_calls=[tool_call])
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="tool_calls")]
        )

    def final_answer():
        tool_call = SimpleNamespace(
            id="submit",
            function=SimpleNamespace(
                name="submit_answer",
                arguments=json.dumps({"answer": answer_json}),
            ),
        )
        message = SimpleNamespace(content="", tool_calls=[tool_call])
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="tool_calls")]
        )

    responses = [reading(index) for index in range(12)] + [final_answer()]
    calls: list[dict] = []

    def completion(**kwargs):
        calls.append(kwargs)
        return responses[len(calls) - 1]

    with patch(
        "snodo.recon._execute_recon_read",
        side_effect=lambda name, args, workspace: "1: x = 1",
    ), patch("litellm.completion", side_effect=completion):
        result = ask_models(
            "Review this change.",
            root=tmp_path,
            models=["m"],
            config=_config(max_tool_turns=40),
        )

    assert len(calls) == 13
    final_call = calls[-1]
    assert final_call["tools"][0]["function"]["name"] == "submit_answer"
    assert final_call["tool_choice"]["function"]["name"] == "submit_answer"
    answer = result.by_model("m")
    assert answer is not None
    assert answer.error is None
    assert answer.readable
    assert answer.findings[0].file == "snodo/a.py"


def test_model_that_uses_up_its_steps_says_so_with_the_review_number(tmp_path: Path):
    from snodo.review.report import render_report

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        return SimpleNamespace(
            result="",
            error="Model returned tool calls instead of an answer after 13 turns.",
            usage=[],
            trace={"turns_used": 13, "ended": "truncated:tool_calls"},
        )

    result = ask_models(
        "Review this change.",
        root=tmp_path,
        models=["m"],
        call=fake,
        config=_config(),
    )

    answer = result.by_model("m")
    assert answer is not None
    assert answer.error == "gave no answer within 12 steps"
    assert answer.reason == "gave no answer within 12 steps"
    assert "The model m gave no answer within 12 steps." in render_report(result)


def test_model_that_answers_with_text_in_another_form_is_told_apart(tmp_path: Path):
    from snodo.review.report import render_report

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        return _answer("I read the files and think the change looks fine.")

    result = ask_models(
        "Review this change.",
        root=tmp_path,
        models=["m"],
        call=fake,
        config=_config(),
    )

    answer = result.by_model("m")
    assert answer is not None
    assert answer.error is None
    assert answer.unreadable
    assert answer.reason == "did not answer in the asked form"
    assert "did not answer in the asked form" in render_report(result)


def test_report_sentences_for_provider_error_and_time_limit(tmp_path: Path):
    from snodo.review.report import render_report

    def fake(project_root, models, query, paths, agent_label, max_turns, max_tokens):
        if models[0] == "broken":
            raise RuntimeError("provider returned an error")
        if models[0] == "slow":
            raise TimeoutError()
        return _answer(_finding_json())

    result = ask_models(
        "Review this change.",
        root=tmp_path,
        models=["ok", "broken", "slow"],
        call=fake,
        config=_config(),
    )

    text = render_report(result)
    assert "The model broken could not answer because the model returned an error." in text
    assert "The model slow could not answer because the time ran out." in text
