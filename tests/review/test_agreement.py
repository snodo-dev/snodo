"""Tests for joining the findings of several models into agreement groups."""

import json

from snodo.review.agreement import (
    Agreement,
    FindingGroup,
    ModelFinding,
    build_agreement_prompt,
    group_findings,
    join_findings,
    parse_group_numbers,
)
from snodo.review.findings import Finding


def _finding(file, line, wrong, effect):
    return Finding(file=file, line=line, wrong=wrong, effect=effect)


SAME_A = _finding(
    "snodo/parser.py",
    42,
    "The guard is skipped when the input is empty.",
    "A bad value reaches the store.",
)
SAME_B = _finding(
    "snodo/parser.py",
    57,
    "Empty input is not rejected before storing.",
    "Stored data can contain invalid values.",
)
ONLY_C = _finding(
    "snodo/parser.py",
    90,
    "The error path drops the original cause.",
    "A failed read looks like an empty read.",
)


def test_two_models_with_the_same_fault_become_one_group_in_their_own_words():
    calls = []

    def call(prompt):
        calls.append(prompt)
        return '{"groups": [[1, 2], [3]]}'

    result = group_findings(
        {"model-a": [SAME_A], "model-b": [SAME_B], "model-c": [ONLY_C]},
        call=call,
    )

    assert isinstance(result, Agreement)
    assert result.compared is True
    assert result.called is True
    assert len(calls) == 1
    assert len(result.groups) == 2

    shared, single = result.groups
    assert isinstance(shared, FindingGroup)
    assert shared.models == ("model-a", "model-b")
    assert shared.model_count == 2
    assert shared.findings == (SAME_A, SAME_B)
    assert [entry.model for entry in shared.entries] == ["model-a", "model-b"]
    assert all(isinstance(entry, ModelFinding) for entry in shared.entries)
    assert shared.primary == SAME_A
    assert shared.wrong == SAME_A.wrong
    assert shared.effect == SAME_A.effect
    # The findings stay in the models' words; only numbers went to the call.
    assert SAME_A.wrong in calls[0]
    assert SAME_B.wrong in calls[0]
    assert SAME_A.wrong not in shared.findings[1].wrong

    assert single.models == ("model-c",)
    assert single.findings == (ONLY_C,)


def test_fault_seen_by_only_one_model_is_kept():
    result = group_findings(
        {"model-a": [SAME_A], "model-b": [SAME_B], "model-c": [ONLY_C]},
        call=lambda _prompt: '{"groups": [[1, 2]]}',
    )

    assert result.groups[0].models == ("model-a", "model-b")
    assert result.groups[1].models == ("model-c",)
    assert result.groups[1].primary == ONLY_C
    assert result.finding_count == 3
    assert len(result.entries) == 3


def test_groups_with_more_models_come_first_then_by_file_and_line():
    a = _finding("z.py", 5, "A wrong.", "A effect.")
    b = _finding("z.py", 8, "B wrong.", "B effect.")
    c = _finding("a.py", 20, "C wrong.", "C effect.")
    d = _finding("a.py", 3, "D wrong.", "D effect.")
    e = _finding("a.py", 9, "E wrong.", "E effect.")
    f = _finding("b.py", 1, "F wrong.", "F effect.")

    # m1: a=1, c=2, e=3, f=4; m2: b=5, d=6.
    result = group_findings(
        {
            "m1": [a, c, e, f],
            "m2": [b, d],
        },
        call=lambda _prompt: '{"groups": [[1, 5], [2], [6], [3], [4]]}',
    )

    assert result.groups[0].models == ("m1", "m2")
    assert result.groups[0].findings == (a, b)
    assert [(group.file, group.line) for group in result.groups] == [
        ("z.py", 5),
        ("a.py", 3),
        ("a.py", 9),
        ("a.py", 20),
        ("b.py", 1),
    ]
    assert result.groups[0].model_count == 2
    assert all(group.model_count == 1 for group in result.groups[1:])


def test_order_puts_more_models_before_file_and_line():
    first = _finding("z.py", 9, "One.", "Effect one.")
    second = _finding("a.py", 1, "Two.", "Effect two.")
    third = _finding("a.py", 2, "Three.", "Effect three.")

    # m1: first=1, second=2; m2: second=3; m3: third=4.
    result = group_findings(
        {"m1": [first, second], "m2": [second], "m3": [third]},
        call=lambda _prompt: '{"groups": [[2, 3], [1], [4]]}',
    )

    assert result.groups[0].primary == second
    assert result.groups[0].models == ("m1", "m2")
    assert result.groups[0].model_count == 2
    assert [group.primary for group in result.groups[1:]] == [third, first]


def test_no_call_is_made_with_one_model_even_with_several_findings():
    def fail(_prompt):
        raise AssertionError("the joining call must not be made")

    result = group_findings({"only-model": [SAME_A, ONLY_C]}, call=fail)

    assert result.called is False
    assert result.compared is True
    assert len(result.groups) == 2
    assert all(group.models == ("only-model",) for group in result.groups)


def test_no_call_is_made_when_only_one_model_found_something():
    calls = []

    def call(prompt):
        calls.append(prompt)
        return '{"groups": [[1]]}'

    result = group_findings(
        {"model-a": [SAME_A, ONLY_C], "model-b": [], "model-c": []},
        call=call,
    )

    assert calls == []
    assert result.called is False
    assert result.compared is True
    assert result.models == ("model-a", "model-b", "model-c")
    assert len(result.groups) == 2


def test_a_failed_call_keeps_every_finding_and_says_they_could_not_be_compared():
    def call(_prompt):
        raise RuntimeError("provider down")

    result = group_findings(
        {"model-a": [SAME_A], "model-b": [SAME_B, ONLY_C]},
        call=call,
    )

    assert result.called is True
    assert result.compared is False
    assert result.uncompared is True
    assert result.comparison_failed is True
    assert "could not be compared" in result.reason
    assert "provider down" in result.reason
    assert "could not be compared" in result.message
    assert len(result.groups) == 3
    assert all(group.model_count == 1 for group in result.groups)
    assert [group.primary for group in result.groups] == [SAME_A, SAME_B, ONLY_C]


def test_an_unreadable_call_answer_is_a_failed_comparison():
    result = group_findings(
        {"model-a": [SAME_A], "model-b": [SAME_B]},
        call=lambda _prompt: "I think these two look similar.",
    )

    assert result.called is True
    assert result.compared is False
    assert "could not be compared" in result.reason
    assert len(result.groups) == 2


def test_a_missing_doubled_and_unknown_number_lose_and_invent_nothing():
    third = _finding("snodo/parser.py", 120, "Third wrong.", "Third effect.")

    result = group_findings(
        {"a": [SAME_A], "b": [SAME_B], "c": [third]},
        # 3 is missing, 2 is doubled, 99 does not exist.
        call=lambda _prompt: '{"groups": [[1, 2, 2, 99], [77]]}',
    )

    assert result.compared is True
    assert len(result.groups) == 2
    assert result.groups[0].models == ("a", "b")
    assert result.groups[0].findings == (SAME_A, SAME_B)
    assert result.groups[1].models == ("c",)
    assert result.groups[1].findings == (third,)
    assert len(result.entries) == 3
    assert {entry.finding for entry in result.entries} == {SAME_A, SAME_B, third}


def test_a_number_named_in_two_groups_is_kept_in_the_first_group_only():
    third = _finding("snodo/parser.py", 120, "Third wrong.", "Third effect.")

    result = group_findings(
        {"a": [SAME_A], "b": [SAME_B], "c": [third]},
        call=lambda _prompt: '{"groups": [[1, 2], [2, 3]]}',
    )

    assert len(result.groups) == 2
    assert result.groups[0].models == ("a", "b")
    assert result.groups[1].models == ("c",)
    assert len(result.entries) == 3


def test_two_findings_of_one_model_in_one_group_count_as_one_model():
    second_from_a = _finding("snodo/parser.py", 44, "Another wording.", "Same effect.")
    b_finding = _finding("snodo/other.py", 1, "Other fault.", "Other effect.")
    c_finding = _finding("snodo/other.py", 2, "Another fault.", "Another effect.")

    result = group_findings(
        {"model-a": [SAME_A, second_from_a], "model-b": [b_finding, c_finding]},
        call=lambda _prompt: '{"groups": [[1, 2], [3, 4]]}',
    )

    # Both groups have two findings of one model, so each is seen by one model.
    assert [group.models for group in result.groups] == [("model-b",), ("model-a",)]
    assert all(group.model_count == 1 for group in result.groups)
    assert [len(group.entries) for group in result.groups] == [2, 2]


def test_two_findings_of_one_model_in_a_shared_group_count_once():
    second_from_a = _finding("snodo/parser.py", 44, "Another wording.", "Same effect.")

    result = group_findings(
        {"model-a": [SAME_A, second_from_a], "model-b": [SAME_B]},
        call=lambda _prompt: '{"groups": [[1, 2, 3]]}',
    )

    group = result.groups[0]
    assert group.models == ("model-a", "model-b")
    assert group.model_count == 2
    assert len(group.entries) == 3
    assert group.findings_by_model()["model-a"] == (SAME_A, second_from_a)
    assert group.findings_by_model()["model-b"] == (SAME_B,)


def test_same_model_twice_does_not_outrank_a_group_with_two_models():
    second_from_a = _finding("a.py", 1, "Another wording.", "Same effect.")
    seen_by_two_1 = _finding("z.py", 9, "Shared one.", "Shared effect one.")
    seen_by_two_2 = _finding("z.py", 10, "Shared two.", "Shared effect two.")

    result = group_findings(
        {
            "model-a": [SAME_A, second_from_a, seen_by_two_1],
            "model-b": [seen_by_two_2],
        },
        # Group [1, 2] has two findings of model-a, so it is seen by one model.
        # Group [3, 4] is seen by model-a and model-b and must come first.
        call=lambda _prompt: '{"groups": [[1, 2], [3, 4]]}',
    )

    assert result.groups[0].models == ("model-a", "model-b")
    assert result.groups[0].model_count == 2
    assert result.groups[1].models == ("model-a",)
    assert result.groups[1].model_count == 1
    assert len(result.groups[1].entries) == 2


def test_call_may_return_an_object_with_result_text():
    class CallResult:
        error = None
        result = '{"groups": [[1, 2]]}'

    result = group_findings(
        {"model-a": [SAME_A], "model-b": [SAME_B]},
        call=lambda _prompt: CallResult(),
    )

    assert result.compared is True
    assert result.groups[0].models == ("model-a", "model-b")


def test_call_may_return_structured_groups():
    result = group_findings(
        {"model-a": [SAME_A], "model-b": [SAME_B]},
        call=lambda _prompt: {"groups": [[1, 2]]},
    )

    assert result.compared is True
    assert len(result.groups) == 1


def test_result_none_is_a_failed_comparison():
    result = group_findings(
        {"model-a": [SAME_A], "model-b": [SAME_B]},
        call=lambda _prompt: None,
    )

    assert result.compared is False
    assert len(result.groups) == 2


def test_prompt_numbers_the_findings_and_asks_only_for_numbers():
    entries = [
        ModelFinding("m1", SAME_A),
        ModelFinding("m2", SAME_B),
    ]
    prompt = build_agreement_prompt(entries)

    assert "1." in prompt
    assert "2." in prompt
    assert SAME_A.wrong in prompt
    assert SAME_B.effect in prompt
    assert "Do not add, remove or rewrite any finding." in prompt
    assert '"groups"' in prompt


def test_parse_group_numbers_accepts_json_and_rejects_text():
    assert parse_group_numbers('{"groups": [[1, 3], [2]]}') == [[1, 3], [2]]
    assert parse_group_numbers("```json\n[[1, 3], [2]]\n```") == [[1, 3], [2]]
    assert parse_group_numbers("1, 3\n2") == [[1, 3], [2]]
    assert parse_group_numbers("two findings belong together") is None
    assert parse_group_numbers("") is None


def test_join_findings_is_an_alias_and_accepts_pairs():
    result = join_findings(
        [("model-a", [SAME_A]), ("model-b", [SAME_B])],
        call=lambda _prompt: json.dumps({"groups": [[1, 2]]}),
    )

    assert result.groups[0].models == ("model-a", "model-b")


def test_result_is_iterable_and_serializable():
    result = group_findings(
        {"model-a": [SAME_A], "model-b": [SAME_B]},
        call=lambda _prompt: '{"groups": [[1, 2]]}',
    )

    assert len(result) == 1
    assert list(result) == [result.groups[0]]
    assert result[0] is result.groups[0]
    data = result.to_dict()
    assert data["compared"] is True
    assert data["called"] is True
    assert data["finding_count"] == 2
    assert data["groups"][0]["models"] == ["model-a", "model-b"]
    assert data["groups"][0]["model_count"] == 2
