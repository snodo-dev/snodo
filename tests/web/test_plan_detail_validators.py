"""Validator categories exposed by the plan detail."""

import pytest

from snodo.web.plan_detail_view import build_plan_detail


def make_plan(tmp_path):
    plan = tmp_path / ".snodo" / "plans" / "example"
    plan.mkdir(parents=True)
    (plan / "plan.yml").write_text("intent: Build it\nwaves: []\n", encoding="utf-8")
    return tmp_path / ".snodo" / "protocol.yml"


def test_validator_categories_and_invalid_entries(tmp_path):
    protocol = make_plan(tmp_path)
    protocol.write_text("""validators:
  - {validator_id: adr, validator_type: architecture}
  - {validator_id: meta-spec, validator_type: architecture}
  - {validator_id: security, validator_type: security}
  - {validator_id: 123, validator_type: quality}
  - {validator_id: invalid, validator_type: 42}
  - not a mapping
  - {validator_id: missing}
""", encoding="utf-8")
    detail = build_plan_detail(tmp_path, "example")
    assert detail["validators"] == {"adr": "architecture", "meta-spec": "architecture", "security": "security"}
    assert detail["intent"] == "Build it"


def test_missing_protocol(tmp_path):
    make_plan(tmp_path)
    detail = build_plan_detail(tmp_path, "example")
    assert detail["validators"] == {}
    assert detail["intent"] == "Build it"


@pytest.mark.parametrize("contents", ["validators: [broken", "validators: wrong", "validators: null", "[]"])
def test_malformed_protocol(tmp_path, contents):
    protocol = make_plan(tmp_path)
    protocol.write_text(contents, encoding="utf-8")
    detail = build_plan_detail(tmp_path, "example")
    assert detail["validators"] == {}
    assert detail["intent"] == "Build it"


def test_protocol_symlink_cannot_escape_project(tmp_path):
    project = tmp_path / "project"
    protocol = make_plan(project)
    outside = tmp_path / "protocol.yml"
    outside.write_text("validators: [{validator_id: secret, validator_type: security}]", encoding="utf-8")
    protocol.symlink_to(outside)
    assert build_plan_detail(project, "example")["validators"] == {}
