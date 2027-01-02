"""Checks that judge ticket wording are not asked about a finished change."""

import json
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from snodo.cli.commands.validate_changes import validate_changes
from snodo.cli.commands.validate_cmd import validate_command


def _write_protocol(root, protocol_text):
    state = root / ".snodo"
    state.mkdir(exist_ok=True)
    (state / "protocol.yml").write_text(protocol_text)
    (state / "state.json").write_text(json.dumps({"current_mode": "producer"}))


def _project(root, protocol_text):
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.co"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    (root / "README.md").write_text("base")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=root, check=True)
    _write_protocol(root, protocol_text)
    (root / "README.md").write_text("head")
    subprocess.run(["git", "commit", "-qam", "head"], cwd=root, check=True)
    base = subprocess.check_output(["git", "rev-parse", "HEAD~"], cwd=root, text=True).strip()
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    return base, head


def _protocol(validators_yaml, validator_ids):
    ids = ", ".join(validator_ids)
    return (
        'protocol_id: contract\nname: Contract\nversion: "1.0.0"\n'
        'modes:\n  - mode_id: producer\n    name: Producer\n'
        f'    tools: [edit, dispatch]\n    validators: [{ids}]\n'
        f'validators:\n{validators_yaml}'
        'disagreement_policy: unanimous\ninitial_mode: producer\n'
    )


def _spec_validator(validator_id="meta-spec", judges_spec=True):
    return (
        f'  - validator_id: {validator_id}\n'
        '    validator_type: architecture\n'
        f'    judges_spec: {"true" if judges_spec else "false"}\n'
        '    criteria: ["Judge the ticket text"]\n'
    )


def _work_validator(validator_id="security", judges_spec=False):
    return (
        f'  - validator_id: {validator_id}\n'
        '    validator_type: security\n'
        f'    judges_spec: {"true" if judges_spec else "false"}\n'
        '    criteria: ["Check security"]\n'
    )


def _pass_run(captured):
    def run(**kwargs):
        from snodo.core.interfaces import ValidatorResult

        captured.update(kwargs)
        return [
            ValidatorResult(
                validator_id=validator.validator_id,
                severity="pass",
                justification="ok",
            )
            for validator in kwargs["validators"]
        ], {}

    return run


def _change_patches(project, captured, completion=None):
    return [
        patch("snodo.infrastructure.paths.resolve_project_root", return_value=str(project)),
        patch(
            "snodo.validators.runner.resolve_validator_completion",
            return_value=(
                completion or MagicMock(),
                "mock-model",
                MagicMock(max_tokens=1500, max_tool_turns=6),
            ),
        ),
        patch("snodo.validators.runner.run_validators", side_effect=_pass_run(captured)),
    ]


def _run_change(project, base, head, *, json_output=True, validator=None, captured=None):
    if captured is None:
        captured = {}
    patches = _change_patches(project, captured)
    for p in patches:
        p.start()
    try:
        return validate_changes(
            task_spec="", phase="pre_execute", protocol=".snodo/protocol.yml",
            mode=None, json_output=json_output, base=base, head=head,
            change_request=None, validator=validator, model=None,
        ), captured
    finally:
        for p in reversed(patches):
            p.stop()


def test_solo_change_never_asks_meta_spec(tmp_path, capsys):
    from snodo.protocols import PROTOCOL_TEMPLATES

    base, head = _project(tmp_path, PROTOCOL_TEMPLATES["solo"])
    result, captured = _run_change(tmp_path, base, head)
    payload = json.loads(capsys.readouterr().out)

    assert result == 0
    selected = [v.validator_id for v in captured["validators"]]
    assert "meta-spec" not in selected
    assert "security" in selected
    assert "architecture" in selected
    assert [r["validator_id"] for r in payload["results"]] == selected
    assert "meta-spec" not in [r["validator_id"] for r in payload["results"]]
    assert payload["skipped_validators"] == (
        "meta-spec was left out because it judges the ticket text, "
        "and a finished change has no ticket text."
    )


def test_change_text_output_names_left_out_checks(tmp_path, capsys):
    protocol = _protocol(
        _spec_validator() + _work_validator(),
        ["meta-spec", "security"],
    )
    base, head = _project(tmp_path, protocol)
    result, _ = _run_change(tmp_path, base, head, json_output=False)
    out = capsys.readouterr().out

    assert result == 0
    assert "meta-spec was left out because it judges the ticket text" in out
    assert "meta-spec [pass]" not in out
    assert "security [pass]" in out


def test_named_ticket_check_for_a_change_ends_like_no_validators(tmp_path, capsys):
    protocol = _protocol(
        _spec_validator() + _work_validator(),
        ["meta-spec", "security"],
    )
    base, head = _project(tmp_path, protocol)
    with patch("snodo.infrastructure.paths.resolve_project_root", return_value=str(tmp_path)), \
         patch("snodo.validators.runner.resolve_validator_completion",
               side_effect=AssertionError("model must not be resolved")), \
         patch("snodo.validators.runner.run_validators",
               side_effect=AssertionError("no check should run")):
        result = validate_changes(
            task_spec="", phase="pre_execute", protocol=".snodo/protocol.yml",
            mode=None, json_output=True, base=base, head=head,
            change_request=None, validator="meta-spec", model=None,
        )
    payload = json.loads(capsys.readouterr().out)

    assert result == 4
    assert payload["ok"] is False
    assert payload["error"].startswith(
        "No pre_execute validators for mode 'producer'."
    )
    assert "meta-spec" in payload["error"]
    assert "judges the ticket text" in payload["error"]


def test_change_with_no_check_left_gives_reason(tmp_path, capsys):
    protocol = _protocol(_spec_validator(), ["meta-spec"])
    base, head = _project(tmp_path, protocol)
    with patch("snodo.infrastructure.paths.resolve_project_root", return_value=str(tmp_path)), \
         patch("snodo.validators.runner.resolve_validator_completion",
               side_effect=AssertionError("model must not be resolved")), \
         patch("snodo.validators.runner.run_validators",
               side_effect=AssertionError("no check should run")):
        result = validate_changes(
            task_spec="", phase="pre_execute", protocol=".snodo/protocol.yml",
            mode=None, json_output=True, base=base, head=head,
            change_request=None, validator=None, model=None,
        )
    payload = json.loads(capsys.readouterr().out)

    assert result == 4
    assert payload["ok"] is False
    assert payload["error"].startswith(
        "No pre_execute validators for mode 'producer'."
    )
    assert "meta-spec was left out because it judges the ticket text" in payload["error"]


def test_ticket_text_is_still_judged_by_meta_spec(tmp_path, capsys):
    protocol = _protocol(_spec_validator(), ["meta-spec"])
    _project(tmp_path, protocol)
    captured = {}
    with patch("snodo.infrastructure.paths.resolve_project_root", return_value=str(tmp_path)), \
         patch("snodo.validators.runner.resolve_validator_completion",
               return_value=(MagicMock(), "mock-model",
                             MagicMock(max_tokens=1500, max_tool_turns=6))), \
         patch("snodo.validators.runner.run_validators", side_effect=_pass_run(captured)):
        result = validate_command(SimpleNamespace(
            task_spec="Write a short intent for the login change.",
            phase="pre_execute", protocol=".snodo/protocol.yml",
            mode=None, json=True, validator=None, model=None,
        ))
    payload = json.loads(capsys.readouterr().out)

    assert result == 0
    assert [v.validator_id for v in captured["validators"]] == ["meta-spec"]
    assert payload["status"] == "pass"
    assert "skipped_validators" not in payload


def test_only_the_mark_decides_not_the_validator_name(tmp_path, capsys):
    protocol = _protocol(
        _spec_validator("meta-spec", judges_spec=False)
        + _work_validator("security", judges_spec=True),
        ["meta-spec", "security"],
    )
    base, head = _project(tmp_path, protocol)
    result, captured = _run_change(tmp_path, base, head)
    payload = json.loads(capsys.readouterr().out)

    assert result == 0
    assert [v.validator_id for v in captured["validators"]] == ["meta-spec"]
    assert payload["skipped_validators"] == (
        "security was left out because it judges the ticket text, "
        "and a finished change has no ticket text."
    )
    assert [r["validator_id"] for r in payload["results"]] == ["meta-spec"]
