"""Tests for the Markdown and data forms of a multi-model review report."""

from __future__ import annotations

import pytest
from types import SimpleNamespace

from snodo.review.agreement import Agreement, FindingGroup, ModelFinding
from snodo.review.ask import AskResult, ModelAnswer
from snodo.review.findings import Answer, Finding
from snodo.review.report import (
    ADVICE_NOTE,
    MAX_COMMENT_CHARS,
    build_report,
    failure_sentence,
    render_report,
)


def _finding(file="snodo/parser.py", line=42, wrong="The guard is skipped.", effect="A bad value reaches the store."):
    return Finding(file=file, line=line, wrong=wrong, effect=effect)


def _answer(model, findings=(), *, error=None, readable=True, text="answer", seconds=1.0, input_tokens=100, output_tokens=50):
    return ModelAnswer(
        model=model,
        answer=Answer(list(findings), readable=readable, text=text, reason="" if readable else "answer could not be read"),
        error=error,
        seconds=seconds,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


def _agreement(*groups, models=()):
    return Agreement(
        groups=tuple(FindingGroup(entries=tuple(ModelFinding(model, finding) for model, finding in group)) for group in groups),
        compared=True,
        called=bool(groups),
        models=tuple(models),
        finding_count=sum(len(group) for group in groups),
    )


def test_two_of_three_models_agree_and_the_other_wording_can_be_opened():
    first = _finding(wrong="The guard is skipped when the input is empty.", effect="A bad value reaches the store.")
    second = _finding(line=57, wrong="Empty input is not rejected before storing.", effect="Stored data can contain invalid values.")
    other = _finding(line=90, wrong="The error path drops the original cause.", effect="A failed read looks like an empty read.")
    answers = AskResult((_answer("model-a", [first]), _answer("model-b", [second]), _answer("model-c", [other])))
    agreement = _agreement(
        [("model-a", first), ("model-b", second)],
        [("model-c", other)],
        models=("model-a", "model-b", "model-c"),
    )

    data = build_report(answers, agreement)
    text = render_report(answers, agreement)

    assert text.startswith("2 findings from 3 models.")
    assert "found by 2 of 3" in text
    assert "model-a" in text and "model-b" in text
    assert first.wrong in text
    assert first.effect in text
    assert second.wrong in text
    assert "<details>" in text and "</details>" in text
    assert "What the other models wrote" in text
    assert ADVICE_NOTE in text
    assert "advice" in text and "does not block" in text

    assert data["schema"] == "snodo.review.v1"
    assert data["finding_count"] == 2
    assert data["groups"][0]["models"] == ["model-a", "model-b"]
    assert data["groups"][0]["model_count"] == 2
    assert data["groups"][0]["of_models"] == 3
    assert data["groups"][0]["wrong"] == first.wrong
    assert data["groups"][0]["others"][0]["model"] == "model-b"
    assert data["groups"][0]["others"][0]["wrong"] == second.wrong
    assert data["advisory"] is True and data["blocks"] is False
    for duplicate in ("missing_findings", "truncated", "advice"):
        assert duplicate not in data


def test_nothing_found_says_so_and_how_many_models_looked():
    answers = AskResult(
        (_answer("one", text="No findings."), _answer("two", text="Nothing found."), _answer("three", text="No issues."))
    )
    agreement = _agreement(models=("one", "two", "three"))

    text = render_report(answers, agreement)
    data = build_report(answers, agreement)

    assert text.startswith("No findings from 3 models.")
    assert "found by" not in text
    assert ADVICE_NOTE in text
    assert data["finding_count"] == 0
    assert data["groups"] == []
    assert data["answered_models"] == ["one", "two", "three"]
    assert "Time:" in text and "Tokens:" in text


def test_no_answer_could_be_read_is_not_reported_as_no_findings():
    answers = AskResult((_answer("unclear", readable=False, text="not an answer"),))
    agreement = _agreement(models=("unclear",))

    text = render_report(answers, agreement)
    data = build_report(answers, agreement)

    assert data["summary"] == (
        "No answer could be read from 1 model. "
        "The model unclear did not answer in the asked form."
    )
    assert text.startswith(data["summary"])
    assert "No findings" not in text
    assert "found by" not in text
    assert ADVICE_NOTE in text
    assert data["answered_models"] == []
    assert data["unreadable"] == [{"model": "unclear", "reason": "answer could not be read"}]



@pytest.mark.parametrize(
    ("second", "sentences"),
    [
        (
            _answer("second", error="Model returned tool calls instead of an answer after 13 turns.", readable=False),
            "The model second gave no answer within 12 steps. "
            "The model first did not answer in the asked form.",
        ),
        (
            _answer("second", readable=False),
            "The model first did not answer in the asked form. "
            "The model second did not answer in the asked form.",
        ),
    ],
)
def test_no_usable_answers_names_each_model_once_in_reason_sentences(second, sentences):
    answers = AskResult((_answer("first", readable=False), second))
    agreement = _agreement(models=("first", "second"))

    summary = build_report(answers, agreement)["summary"]

    assert summary == "No answer could be read from 2 models. " + sentences
    assert render_report(answers, agreement).startswith(summary)


def test_an_answer_that_could_not_be_read_is_reported_too():
    broken = '{"findings": [{"file": "snodo/a.py", '
    answers = AskResult(
        (
            _answer("good", text="No findings."),
            _answer("unclear", readable=False, text=broken),
        )
    )
    agreement = _agreement(models=("good", "unclear"))

    text = render_report(answers, agreement)
    data = build_report(answers, agreement)

    assert text.startswith("No findings from 1 model.")
    assert "from 2 models" not in text
    assert "1 answer could not be read: unclear" in text
    assert data["answered_models"] == ["good"]
    assert data["unreadable"][0]["model"] == "unclear"


def test_one_model_that_failed_is_named_with_its_reason():
    finding = _finding()
    answers = AskResult(
        (
            _answer("one", [finding]),
            _answer("broken", error="provider returned an error", readable=False),
            _answer("three", [finding]),
        )
    )
    agreement = _agreement(
        [("one", finding), ("three", finding)],
        models=("one", "broken", "three"),
    )

    text = render_report(answers, agreement)
    data = build_report(answers, agreement)

    assert text.startswith("1 finding from 2 of 3 models.")
    assert "The model broken could not answer because the model returned an error." in text
    assert "found by 2 of 2" in text
    assert "found by 2 of 3" not in text
    assert data["failed"] == [{"model": "broken", "reason": "provider returned an error"}]
    assert data["answered_models"] == ["one", "three"]
    assert data["groups"][0]["of_models"] == 2


@pytest.mark.parametrize(
    ("error", "sentence"),
    [
        (
            "all models failed; tried openai/broken (litellm.ServiceUnavailableError: ServiceUnavailableError: OpenAIException - overloaded)",
            "The model openai/broken could not answer because the provider is overloaded.",
        ),
        (
            "litellm.AuthenticationError: Incorrect API key provided",
            "The model openai/broken could not answer because the key was refused.",
        ),
        (
            "litellm.NotFoundError: The model does not exist",
            "The model openai/broken could not answer because the model does not exist.",
        ),
        (
            "timed out after 60 seconds",
            "The model openai/broken could not answer because the time ran out.",
        ),
    ],
)
def test_a_failure_is_one_short_sentence_and_the_full_error_is_in_json(error, sentence):
    answers = AskResult(
        (
            _answer("one", text="No findings."),
            _answer("openai/broken", error=error, readable=False),
        )
    )
    agreement = _agreement(models=("one", "openai/broken"))

    text = render_report(answers, agreement)
    data = build_report(answers, agreement)

    assert sentence in text
    assert error not in text
    assert data["failed"] == [{"model": "openai/broken", "reason": error}]


def test_a_comparison_sentence_begins_with_a_capital_letter():
    finding = _finding()
    answers = AskResult((_answer("model-a", [finding]), _answer("model-b", [finding])))
    agreement = Agreement(
        groups=(
            FindingGroup(entries=(ModelFinding("model-a", finding),)),
            FindingGroup(entries=(ModelFinding("model-b", finding),)),
        ),
        compared=False,
        called=True,
        reason="the findings could not be compared: the answer had no readable numbers",
        models=("model-a", "model-b"),
        finding_count=2,
    )

    text = render_report(answers, agreement)
    data = build_report(answers, agreement)

    assert "The findings could not be compared." in text
    assert "the answer had no readable numbers" not in text
    assert "named by model-a" in text
    assert "named by model-b" in text
    assert "found by" not in text
    assert "of 2" not in text
    assert data["comparison"]["compared"] is False
    assert "the answer had no readable numbers" in data["comparison"]["reason"]


def test_a_cost_of_zero_counts_as_not_reported():
    finding = _finding()
    answers = AskResult((
        ModelAnswer(
            model="model-a",
            answer=Answer([finding], readable=True, text="answer", reason=""),
            seconds=1.0,
            input_tokens=100,
            output_tokens=50,
            cost_usd=0.0,
        ),
    ))
    agreement = Agreement(
        groups=(FindingGroup(entries=(ModelFinding("model-a", finding),)),),
        compared=True,
        called=True,
        models=("model-a",),
        finding_count=1,
        cost_usd=0.0,
    )

    text = render_report(answers, agreement)
    data = build_report(answers, agreement)

    assert "Cost: not reported" in text
    assert "Cost: $0.0000" not in text
    assert "reported by some models only" not in text
    assert data["cost_usd"] is None
    assert data["cost_reported"] is False
    assert data["comparison"]["cost_usd"] is None
    assert "Cost: not reported" in render_report(answers, agreement, cost_usd=0)
    assert build_report(answers, agreement, cost_usd=0)["cost_usd"] is None


def test_model_text_cannot_break_layout_call_people_or_add_html():
    finding = _finding(
        file="snodo/weird|file.py",
        wrong="A | pipe and a ``` fence and ~~~ fence and @someone and <script>alert(1)</script>",
        effect="Line one\n\n# heading\n</details><img src=x onerror=alert(1)>",
    )
    answers = AskResult((_answer("model-a", [finding]),))
    agreement = _agreement([("model-a", finding)], models=("model-a",))

    text = render_report(answers, agreement)

    assert "```" not in text
    assert "~~~" not in text
    assert "\\|" in text
    assert "@someone" not in text
    assert "<script>" not in text
    assert "<img" not in text
    assert "&lt;script&gt;" in text
    assert "\n# heading" not in text
    assert "pipe and a" in text
    assert "model-a" in text


def test_more_findings_than_fit_are_left_out_from_the_end_with_a_sentence():
    groups = []
    for index in range(300):
        finding = _finding(
            file=f"snodo/file_{index}.py",
            line=index + 1,
            wrong=f"The guard number {index} is skipped. " + "x" * 300,
            effect=f"Bad value {index} reaches the store. " + "y" * 300,
        )
        groups.append((("model-a", finding),))
    answers = AskResult((_answer("model-a", [group[0][1] for group in groups]),))
    agreement = _agreement(*groups, models=("model-a",))

    text = render_report(answers, agreement)
    data = build_report(answers, agreement)

    assert len(text) <= MAX_COMMENT_CHARS
    assert "missing because the report is too long" in text
    assert "left out from the end" in text
    assert data["missing_finding_count"] > 0
    assert "missing_findings" not in data
    assert data["shown_finding_count"] + data["missing_finding_count"] == 300
    assert data["report_truncated"] is True
    assert "truncated" not in data
    assert len(data["groups"]) == 300
    assert "snodo/file_0.py:1" in text
    assert "snodo/file_299.py:300" not in text
    assert "Time:" in text and "Tokens:" in text
    assert ADVICE_NOTE in text


def test_no_cost_reported_is_not_guessed_and_reported_cost_is_shown():
    finding = _finding()
    answers = AskResult((_answer("model-a", [finding], seconds=2.5),))
    agreement = _agreement([("model-a", finding)], models=("model-a",))

    text = render_report(answers, agreement)
    data = build_report(answers, agreement)
    assert "Cost: not reported" in text
    assert "$" not in text
    assert data["cost_usd"] is None
    assert data["cost_reported"] is False
    assert "2.5s" in text
    assert "150" in text

    with_cost = render_report(answers, agreement, cost_usd=0.0123)
    assert "Cost: $0.0123" in with_cost
    assert build_report(answers, agreement, cost_usd=0.0123)["cost_usd"] == 0.0123


def test_omitted_files_and_json_data_are_shown_in_the_footer():
    finding = _finding()
    answers = AskResult((_answer("model-a", [finding]),))
    agreement = _agreement([("model-a", finding)], models=("model-a",))
    question = SimpleNamespace(omitted_files=("snodo/big_file.py", "docs/big.md"), truncated=True)

    text = render_report(answers, agreement, question=question)
    payload = build_report(answers, agreement, question=question)

    assert "not shown to the models" in text
    assert "snodo/big_file.py" in text and "docs/big.md" in text
    assert payload["schema"] == "snodo.review.v1"
    assert payload["omitted_files"] == ["snodo/big_file.py", "docs/big.md"]
    assert payload["diff_truncated"] is True
    assert payload["groups"][0]["file"] == finding.file


def test_report_does_not_carry_a_verdict_word_or_grade():
    finding = _finding()
    answers = AskResult((_answer("model-a", [finding]),))
    agreement = _agreement([("model-a", finding)], models=("model-a",))

    text = render_report(answers, agreement)
    for word in ("MERGED", "MINOR REWORK", "MAJOR REWORK", "REJECTED"):
        assert word not in text
    assert "grade" not in text.lower()
    assert build_report(answers, agreement)["blocks"] is False


def test_comparison_tokens_time_and_cost_are_part_of_the_report_numbers():
    finding = _finding()
    answers = AskResult((
        _answer("model-a", [finding], seconds=1.0, input_tokens=100, output_tokens=50),
        _answer("model-b", [finding], seconds=2.0, input_tokens=80, output_tokens=20),
    ))
    agreement = Agreement(
        groups=(FindingGroup(entries=(ModelFinding("model-a", finding), ModelFinding("model-b", finding))),),
        compared=True,
        called=True,
        models=("model-a", "model-b"),
        finding_count=1,
        seconds=0.5,
        input_tokens=40,
        output_tokens=10,
        cost_usd=0.003,
    )

    data = build_report(answers, agreement)
    text = render_report(answers, agreement)

    assert data["input_tokens"] == 220
    assert data["output_tokens"] == 80
    assert data["tokens"] == 300
    assert data["seconds"] == 2.5
    assert data["model_seconds"] == 3.5
    assert data["comparison"]["tokens"] == 50
    assert data["comparison"]["seconds"] == 0.5
    assert data["comparison"]["cost_usd"] == 0.003
    assert data["cost_usd"] == 0.003
    assert "Tokens: 300 (220 in, 80 out)" in text
    assert "Time: 2.5s (model time 3.5s)" in text


def test_a_model_that_uses_up_its_steps_is_told_apart_from_other_failures():
    raw_error = "Model returned tool calls instead of an answer after 13 turns."
    answers = AskResult(
        (
            _answer("read-on", error=raw_error, readable=False),
            _answer("good", text="No findings."),
        )
    )
    agreement = _agreement(models=("read-on", "good"))

    text = render_report(answers, agreement)
    data = build_report(answers, agreement)

    assert "The model read-on gave no answer within 12 steps." in text
    assert "the model returned an error" not in text
    assert "after 13 turns" not in text
    assert data["failed"] == [{"model": "read-on", "reason": raw_error}]


def test_a_model_that_answered_with_text_in_another_form_is_told_apart():
    answers = AskResult(
        (
            _answer("unclear", readable=False, text="I read the change and it is fine."),
            _answer("good", text="No findings."),
        )
    )
    agreement = _agreement(models=("unclear", "good"))

    text = render_report(answers, agreement)

    assert "The model unclear did not answer in the asked form." in text
    assert "the model returned an error" not in text


def test_steps_sentence_ignores_the_wrong_turn_count_and_uses_the_step_limit():
    assert failure_sentence(
        "m", "Model returned tool calls instead of an answer after 13 turns."
    ) == "The model m gave no answer within 12 steps."
    assert failure_sentence("m", "gave no answer within 12 steps") == (
        "The model m gave no answer within 12 steps."
    )
    assert failure_sentence("m", "answer could not be read") == (
        "The model m did not answer in the asked form."
    )


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            "litellm.InternalServerError: HTTP 500",
            "The model m could not answer because the model server failed.",
        ),
        (
            "litellm.BadGatewayError: HTTP 502 Bad Gateway",
            "The model m could not answer because the model server failed.",
        ),
        (
            "HTTP 504 Gateway Timeout",
            "The model m could not answer because the model server failed.",
        ),
        (
            "litellm.APIConnectionError: Connection reset by peer",
            "The model m could not answer because the connection was lost or refused.",
        ),
        (
            "litellm.APIConnectionError: Connection refused",
            "The model m could not answer because the connection was lost or refused.",
        ),
        (
            "litellm.BadRequestError: maximum context length is 262144 tokens",
            "The model m could not answer because the text was too long for the model.",
        ),
        (
            "empty answer",
            "The model m could not answer because the answer was empty.",
        ),
        (
            "litellm.ContentPolicyViolationError: the provider blocked the request",
            "The model m could not answer because the error was ContentPolicyViolationError.",
        ),
        (
            "request failed with HTTP 418",
            "The model m could not answer because the HTTP code was 418.",
        ),
        (
            "litellm.ServiceUnavailableError: overloaded",
            "The model m could not answer because the provider is overloaded.",
        ),
        (
            "litellm.AuthenticationError: Incorrect API key provided",
            "The model m could not answer because the key was refused.",
        ),
        (
            "litellm.NotFoundError: The model does not exist",
            "The model m could not answer because the model does not exist.",
        ),
        (
            "timed out after 60 seconds",
            "The model m could not answer because the time ran out.",
        ),
        (
            "Model returned tool calls instead of an answer after 13 turns.",
            "The model m gave no answer within 12 steps.",
        ),
        (
            "answer could not be read",
            "The model m did not answer in the asked form.",
        ),
    ],
)
def test_failure_sentence_names_each_kind_of_error(error, expected):
    assert failure_sentence("m", error) == expected


def test_failure_sentence_never_shows_an_address_a_key_or_provider_text():
    error = (
        "litellm.ContentPolicyViolationError: request to "
        "https://api.example.com/v1/chat with key sk-secret-abc123 "
        "was blocked by the provider"
    )

    sentence = failure_sentence("m5/mistral5-nano", error)

    assert "ContentPolicyViolationError" in sentence
    assert "api.example.com" not in sentence
    assert "sk-secret-abc123" not in sentence
    assert "blocked by the provider" not in sentence
