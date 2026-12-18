"""Tests for the bounded protocol execution and queue scalar edit helper."""

import yaml
import pytest

from snodo.protocol_scalar_edit import SCALAR_FIELDS, ScalarEditError, apply_scalar_edits


FIXTURE = '''# top comment
protocol_id: "demo"
# execution comments
execution:
  max_recovery_depth: 3
  # delivery comment
  delivery: local_merge

# queue comments
queue:
  non_blocking: false
  parallel_runs: 1

# trailing comment
disagreement_policy: "majority"
'''

WITHOUT_QUEUE = '''protocol_id: "demo"
execution:
  max_recovery_depth: 3
  delivery: local_merge
'''


def test_allow_list_has_exactly_eight_named_fields():
    assert SCALAR_FIELDS == {
        "execution": frozenset({
            "max_retries", "branch_ttl_days", "max_recovery_depth",
            "max_total_fix_attempts", "branch_prefix", "base_branch",
        }),
        "queue": frozenset({"parallel_runs", "non_blocking"}),
    }
    assert sum(len(fields) for fields in SCALAR_FIELDS.values()) == 8


def test_empty_edits_return_input_unchanged():
    assert apply_scalar_edits(FIXTURE, []) == (FIXTURE, [])


def test_replace_keeps_inline_comment_and_reports_change():
    text = 'execution:\n  max_retries: 2  # keep this\n  delivery: local_merge\n'
    out, changes = apply_scalar_edits(
        text, [{"section": "execution", "field": "max_retries", "value": 5}]
    )
    assert out == 'execution:\n  max_retries: 5  # keep this\n  delivery: local_merge\n'
    assert changes == [
        {"section": "execution", "field": "max_retries", "before": 2, "after": 5}
    ]


def test_replace_keeps_comment_after_quoted_hash():
    text = 'execution:\n  base_branch: "main#one" # keep\n  delivery: local_merge\n'
    out, _ = apply_scalar_edits(
        text, [{"section": "execution", "field": "base_branch", "value": "main#two"}]
    )
    assert out == 'execution:\n  base_branch: "main#two" # keep\n  delivery: local_merge\n'


def test_insert_into_existing_section_after_last_key_keeps_comments():
    out, changes = apply_scalar_edits(
        FIXTURE, [{"section": "execution", "field": "max_retries", "value": 5}]
    )
    assert (
        "  # delivery comment\n  delivery: local_merge\n  max_retries: 5\n\n# queue comments\n"
        in out
    )
    assert changes == [
        {"section": "execution", "field": "max_retries", "before": None, "after": 5}
    ]
    assert yaml.safe_load(out)["execution"]["max_retries"] == 5
    assert yaml.safe_load(out)["execution"]["delivery"] == "local_merge"


def test_create_absent_section_separated_by_blank_line():
    out, changes = apply_scalar_edits(
        WITHOUT_QUEUE, [{"section": "queue", "field": "non_blocking", "value": True}]
    )
    assert out == WITHOUT_QUEUE + "\nqueue:\n  non_blocking: true\n"
    assert changes == [
        {"section": "queue", "field": "non_blocking", "before": None, "after": True}
    ]


def test_null_removes_key_and_missing_removal_is_noop():
    out, changes = apply_scalar_edits(
        FIXTURE, [{"section": "execution", "field": "max_recovery_depth", "value": None}]
    )
    assert "  max_recovery_depth: 3\n" not in out
    assert "# execution comments\n" in out
    assert "# delivery comment\n" in out
    assert changes == [
        {"section": "execution", "field": "max_recovery_depth", "before": 3, "after": None}
    ]
    assert apply_scalar_edits(
        FIXTURE, [{"section": "execution", "field": "max_retries", "value": None}]
    ) == (FIXTURE, [])
    assert apply_scalar_edits(
        WITHOUT_QUEUE, [{"section": "queue", "field": "parallel_runs", "value": None}]
    ) == (WITHOUT_QUEUE, [])


def test_removing_last_key_leaves_section_empty():
    text = "execution:\n  max_retries: 2\nqueue:\n  non_blocking: false\n"
    out, _ = apply_scalar_edits(
        text, [{"section": "execution", "field": "max_retries", "value": None}]
    )
    assert out == "execution:\nqueue:\n  non_blocking: false\n"
    assert yaml.safe_load(out) == {"execution": None, "queue": {"non_blocking": False}}


def test_two_edits_to_one_section():
    out, changes = apply_scalar_edits(FIXTURE, [
        {"section": "queue", "field": "parallel_runs", "value": 4},
        {"section": "queue", "field": "non_blocking", "value": True},
    ])
    assert yaml.safe_load(out)["queue"] == {"non_blocking": True, "parallel_runs": 4}
    assert changes == [
        {"section": "queue", "field": "parallel_runs", "before": 1, "after": 4},
        {"section": "queue", "field": "non_blocking", "before": False, "after": True},
    ]
    out, changes = apply_scalar_edits(WITHOUT_QUEUE, [
        {"section": "queue", "field": "non_blocking", "value": True},
        {"section": "queue", "field": "parallel_runs", "value": 3},
    ])
    assert yaml.safe_load(out)["queue"] == {"non_blocking": True, "parallel_runs": 3}
    assert [change["field"] for change in changes] == ["non_blocking", "parallel_runs"]


def test_newline_style_is_preserved():
    text = FIXTURE.replace("\n", "\r\n")
    out, _ = apply_scalar_edits(text, [
        {"section": "execution", "field": "max_retries", "value": 4},
        {"section": "execution", "field": "max_recovery_depth", "value": 2},
    ])
    assert "\r\n" in out and "\n" not in out.replace("\r\n", "")
    assert out.endswith("\r\n")

    no_tail = text.rstrip("\r\n")
    out2, _ = apply_scalar_edits(
        no_tail, [{"section": "execution", "field": "max_retries", "value": 4}]
    )
    assert "\r\n" in out2 and "\n" not in out2.replace("\r\n", "")
    assert not out2.endswith("\r\n")


@pytest.mark.parametrize("edit", [
    {"section": "other", "field": "max_retries", "value": 3},
    {"section": "disagreement_policy", "field": "value", "value": "unanimous"},
    {"section": "rules", "field": "value", "value": []},
    {"section": "execution", "field": "unknown", "value": 3},
    {"section": "execution", "field": "max_retries", "value": 3, "extra": True},
    {"section": "execution", "field": "max_retries"},
    "not-a-mapping",
])
def test_unknown_section_field_and_extra_key_are_refused(edit):
    with pytest.raises(ScalarEditError):
        apply_scalar_edits(FIXTURE, [edit])


@pytest.mark.parametrize("field", [
    "tools", "write_allowed_prefixes", "integrations", "rules", "prepare_command",
    "delivery", "delivery_remote", "auto_merge", "disagreement_policy",
])
def test_security_sensitive_fields_are_refused(field):
    with pytest.raises(ScalarEditError):
        apply_scalar_edits(FIXTURE, [{"section": "execution", "field": field, "value": "x"}])


@pytest.mark.parametrize(("section", "field", "value"), [
    ("execution", "max_retries", -1),
    ("execution", "max_retries", 11),
    ("execution", "branch_ttl_days", 0),
    ("execution", "branch_ttl_days", 31),
    ("execution", "max_recovery_depth", -1),
    ("execution", "max_recovery_depth", 21),
    ("execution", "max_total_fix_attempts", 0),
    ("execution", "max_total_fix_attempts", 101),
    ("queue", "parallel_runs", 0),
    ("queue", "parallel_runs", -1),
])
def test_out_of_range_values_are_refused(section, field, value):
    with pytest.raises(ScalarEditError):
        apply_scalar_edits(FIXTURE, [{"section": section, "field": field, "value": value}])


@pytest.mark.parametrize(("section", "field", "value"), [
    ("execution", "max_retries", True),
    ("execution", "max_retries", "3"),
    ("execution", "branch_ttl_days", 7.0),
    ("execution", "max_recovery_depth", False),
    ("execution", "max_total_fix_attempts", "10"),
    ("execution", "branch_prefix", 5),
    ("execution", "base_branch", 5),
    ("queue", "parallel_runs", True),
    ("queue", "parallel_runs", "1"),
    ("queue", "parallel_runs", 1.0),
    ("queue", "non_blocking", 1),
    ("queue", "non_blocking", 0),
    ("queue", "non_blocking", "true"),
])
def test_wrong_types_are_refused(section, field, value):
    with pytest.raises(ScalarEditError):
        apply_scalar_edits(FIXTURE, [{"section": section, "field": field, "value": value}])


@pytest.mark.parametrize("value", [
    "task", "release-1_2.3", "feat/x", "A.b/c_d-e",
])
def test_valid_branch_prefixes_are_accepted(value):
    out, _ = apply_scalar_edits(
        FIXTURE, [{"section": "execution", "field": "branch_prefix", "value": value}]
    )
    assert yaml.safe_load(out)["execution"]["branch_prefix"] == value


@pytest.mark.parametrize("value", [
    "", "-lead", "a..b", "has space", "bad*", "tab\tx", "colon:bad", "quote\"x",
])
def test_bad_branch_prefix_is_refused(value):
    with pytest.raises(ScalarEditError):
        apply_scalar_edits(
            FIXTURE, [{"section": "execution", "field": "branch_prefix", "value": value}]
        )


@pytest.mark.parametrize("value", ["current", "main", "feature/x", "abc123", "a" * 40])
def test_valid_base_branches_are_accepted(value):
    out, _ = apply_scalar_edits(
        FIXTURE, [{"section": "execution", "field": "base_branch", "value": value}]
    )
    assert yaml.safe_load(out)["execution"]["base_branch"] == value


@pytest.mark.parametrize("value", ["", "main branch", "-bad", "tab\tx", "line\nbreak"])
def test_bad_base_branch_is_refused(value):
    with pytest.raises(ScalarEditError):
        apply_scalar_edits(
            FIXTURE, [{"section": "execution", "field": "base_branch", "value": value}]
        )


@pytest.mark.parametrize(("text", "edit"), [
    (
        "execution: {max_retries: 3}\n",
        {"section": "execution", "field": "max_retries", "value": 4},
    ),
    (
        "queue: {non_blocking: true}\n",
        {"section": "queue", "field": "non_blocking", "value": False},
    ),
    (
        "execution: []\n",
        {"section": "execution", "field": "max_retries", "value": 4},
    ),
])
def test_flow_style_section_is_refused(text, edit):
    with pytest.raises(ScalarEditError, match="flow style"):
        apply_scalar_edits(text, [edit])


@pytest.mark.parametrize("text", [
    "execution:\n  base_branch: |\n    main\n",
    "execution:\n  max_retries:\n    3\n",
])
def test_multiline_key_value_is_refused(text):
    with pytest.raises(ScalarEditError, match="spans several lines"):
        apply_scalar_edits(
            text, [{"section": "execution", "field": "max_retries", "value": 4}]
        )
