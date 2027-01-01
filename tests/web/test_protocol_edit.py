"""Tests for comment-preserving protocol edits."""

import yaml
import pytest

from snodo.protocol_store import ProtocolEditError, apply_protocol_edits


FIXTURE = '''# header stays
modes:
  - mode_id: "producer"
    validators:
      - "one"
validators:
  - validator_id: "one"
    validator_type: "quality"
    evaluation_phase: "pre_execute"
    # cap comment
    severity_cap: "warn"
    tools:
      - "read_file"
    criteria:
      - 'Keep: this "quote"'
      # attached comment
      - "Second criterion"

  - validator_id: "unused"
    validator_type: "architecture"
    criteria:
      - "Untouched"
'''


def test_validator_edits_keep_surrounding_bytes_and_escape_scalars():
    value = 'quotes " : slash \\ café'
    output, changes = apply_protocol_edits(FIXTURE, [{
        "validator_id": "one", "type": value, "phase": "post_execute",
        "severity_cap": None, "tools": [], "criteria": [value, "Second criterion"],
        "max_tool_turns": 4,
    }])
    parsed = yaml.safe_load(output)
    assert parsed["validators"][0]["validator_id"] == "one"
    assert parsed["validators"][0]["validator_type"] == value
    assert parsed["validators"][0]["evaluation_phase"] == "post_execute"
    assert "severity_cap" not in parsed["validators"][0]
    assert "tools" not in parsed["validators"][0]
    assert parsed["validators"][0]["max_tool_turns"] == 4
    assert parsed["validators"][0]["criteria"] == [value, "Second criterion"]
    assert "# header stays\nmodes:" in output
    assert '# attached comment' in output
    assert 'validator_id: "unused"' in output
    assert len(changes) == 6


def test_mode_empty_list_can_be_removed_and_repopulated():
    out, _ = apply_protocol_edits(FIXTURE, [{"mode_id": "producer", "remove_validator": "one"}])
    assert yaml.safe_load(out)["modes"][0]["validators"] == []
    out, _ = apply_protocol_edits(out, [{"mode_id": "producer", "add_validator": "one"}])
    assert yaml.safe_load(out)["modes"][0]["validators"] == ["one"]


def test_empty_criteria_remains_list_and_noop_is_identical():
    assert apply_protocol_edits(FIXTURE, []) == (FIXTURE, [])
    out, _ = apply_protocol_edits(FIXTURE, [{"validator_id": "one", "criteria": []}])
    assert yaml.safe_load(out)["validators"][0]["criteria"] == []


def test_unknown_ids_raise_and_windows_line_endings_survive():
    with pytest.raises(ProtocolEditError, match="unknown validator"):
        apply_protocol_edits(FIXTURE, [{"validator_id": "missing", "phase": "pre_execute"}])
    text = FIXTURE.replace("\n", "\r\n").rstrip("\r\n")
    output, _ = apply_protocol_edits(text, [{"validator_id": "one", "phase": "post_execute"}])
    assert "\r\n" in output and "\n" not in output.replace("\r\n", "")
    assert not output.endswith("\r\n")


def test_repository_protocol_criteria_edit_is_local():
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / ".snodo" / "protocol.yml").read_text()
    before = yaml.safe_load(text)
    target = next(v for v in before["validators"] if v["validator_id"] == "security")
    criteria = list(target["criteria"])
    criteria.append("editor test criterion")
    output, _ = apply_protocol_edits(text, [{"validator_id": "security", "criteria": criteria}])
    assert yaml.safe_load(output)["validators"][0]["criteria"] == criteria
    assert output.replace('      - "editor test criterion"\n', "") == text



def test_type_edit_alone_changes_only_target_validator_block():
    output, changes = apply_protocol_edits(FIXTURE, [{"validator_id": "one", "type": "security"}])
    assert yaml.safe_load(output)["validators"][0]["validator_type"] == "security"
    assert len(changes) == 1
    untouched = FIXTURE[FIXTURE.index('  - validator_id: "unused"'):]
    assert output[output.index('  - validator_id: "unused"'):] == untouched
    assert output[:FIXTURE.index('  - validator_id: "one"')] == FIXTURE[:FIXTURE.index('  - validator_id: "one"')]


def test_severity_cap_edit_alone_is_visible():
    output, changes = apply_protocol_edits(FIXTURE, [{"validator_id": "one", "severity_cap": "block"}])
    assert yaml.safe_load(output)["validators"][0]["severity_cap"] == "block"
    assert changes[0]["field"] == "severity_cap"
    assert "    # cap comment\n" in output


def test_tools_edit_alone_can_remove_key():
    output, changes = apply_protocol_edits(FIXTURE, [{"validator_id": "one", "tools": []}])
    assert "    tools:" not in output
    assert yaml.safe_load(output)["validators"][0].get("tools") is None
    assert changes[0]["after"] == []


def test_mode_edit_is_local_and_unknown_mode_raises():
    marker = '    validators:\n      - "one"\n'
    output, _ = apply_protocol_edits(FIXTURE, [{"mode_id": "producer", "remove_validator": "one"}])
    assert output == FIXTURE.replace(marker, "    validators: []\n")
    with pytest.raises(ProtocolEditError, match="unknown mode id"):
        apply_protocol_edits(FIXTURE, [{"mode_id": "missing", "remove_validator": "one"}])


def test_max_tool_turns_add_change_and_remove_preserves_other_lines():
    added, _ = apply_protocol_edits(FIXTURE, [{"validator_id": "one", "max_tool_turns": 4}])
    assert added == FIXTURE.replace('  - validator_id: "one"\n', '  - validator_id: "one"\n    max_tool_turns: 4\n')
    changed, _ = apply_protocol_edits(added, [{"validator_id": "one", "max_tool_turns": 200}])
    assert changed == added.replace("max_tool_turns: 4", "max_tool_turns: 200")
    removed, _ = apply_protocol_edits(changed, [{"validator_id": "one", "max_tool_turns": ""}])
    assert removed == FIXTURE
    assert apply_protocol_edits(removed, [{"validator_id": "one", "max_tool_turns": None}])[0] == FIXTURE


@pytest.mark.parametrize("value", [0, 201, True, 2.5, "4"])
def test_max_tool_turns_invalid(value):
    with pytest.raises(ProtocolEditError, match="one.*max_tool_turns.*1 to 200"):
        apply_protocol_edits(FIXTURE, [{"validator_id": "one", "max_tool_turns": value}])


def test_unknown_check_key_is_rejected():
    with pytest.raises(ProtocolEditError, match="one.*mystery.*supported keys:.*max_tool_turns"):
        apply_protocol_edits(FIXTURE, [{"validator_id": "one", "mystery": 3}])
