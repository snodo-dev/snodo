"""Tests for the operator-only protocol apply command."""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest
import yaml
from typer.main import get_command
from typer.testing import CliRunner

from snodo.cli.commands import protocol_apply
from snodo.cli.commands.protocol_apply import protocol_apply_command
from snodo.cli.commands.protocol_cmd import app
from snodo.infrastructure.session import SessionManager
from snodo.infrastructure.state import ProjectState, write_state
from snodo.mcp.decision_handlers import PROTOCOL_EDIT_TYPE, PROTOCOL_PROPOSAL_KEY
from snodo.mcp.tools import TOOL_REGISTRY
from snodo.protocol_proposal import read_protocol_proposal
from snodo.protocol_store import ProtocolEtagMismatch, ProtocolWriteError


REPO_PROTOCOL = Path(__file__).resolve().parents[2] / ".snodo" / "protocol.yml"
JUSTIFICATION = "Move the first validator to post-execute"
EVIDENCE = ["t1", "j_42", "audit:17"]


def _setup(tmp_path, monkeypatch, *, etag_override=None, edits=None):
    home = tmp_path / "home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    project = tmp_path / "project"
    protocol_path = project / ".snodo" / "protocol.yml"
    protocol_path.parent.mkdir(parents=True)
    original = REPO_PROTOCOL.read_text(encoding="utf-8")
    protocol_path.write_text(original, encoding="utf-8")
    validator = yaml.safe_load(original)["validators"][0]
    chosen_edits = edits or [
        {"validator_id": validator["validator_id"], "phase": "post_execute"}
    ]
    etag = hashlib.sha256(protocol_path.read_bytes()).hexdigest()
    proposal = {
        "type": PROTOCOL_EDIT_TYPE,
        "edits": chosen_edits,
        "etag": etag_override if etag_override is not None else etag,
        "justification": JUSTIFICATION,
        "evidence_refs": list(EVIDENCE),
        "proposed_by": "agent",
        "timestamp": "2026-12-20T10:00:00+00:00",
        "status": "pending",
    }
    manager = SessionManager()
    session = manager.create_session("decide", str(project))
    write_state(
        str(project),
        ProjectState(
            current_mode="decide",
            active_session={"decide": session.session_id},
        ),
    )
    manager.update_decision(
        session.session_id,
        "pending_decisions",
        {PROTOCOL_PROPOSAL_KEY: proposal},
    )
    monkeypatch.setattr(
        protocol_apply, "require_project_root", lambda: str(project)
    )
    return {
        "project": project,
        "path": protocol_path,
        "original": original,
        "etag": etag,
        "edits": chosen_edits,
        "proposal": proposal,
        "manager": manager,
        "session": session,
    }


def _terminal(monkeypatch, *, stdin=True, stdout=True):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: stdin)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: stdout)


def _fail_prompt(prompt=""):
    raise AssertionError("must not prompt")


def _answer(monkeypatch, answer):
    prompts = []

    def fake_input(prompt=""):
        prompts.append(prompt)
        if isinstance(answer, BaseException):
            raise answer
        if callable(answer):
            return answer(prompt)
        return answer

    monkeypatch.setattr("builtins.input", fake_input)
    return prompts


def _backups(protocol_path):
    return sorted(
        path
        for path in protocol_path.parent.iterdir()
        if path.name.startswith("protocol.yml.bak-")
    )


def test_apply_is_registered_next_to_schema_validate_and_diff():
    commands = get_command(app).commands
    assert {"schema", "validate", "diff", "apply"} <= set(commands)
    options = [
        option
        for param in commands["apply"].params
        for option in param.opts
    ]
    assert not any(
        option in {"--yes", "-y"} or option.startswith("--yes=")
        for option in options
    )


def test_non_terminal_input_is_refused(tmp_path, monkeypatch, capsys):
    state = _setup(tmp_path, monkeypatch)
    _terminal(monkeypatch, stdin=False, stdout=True)
    prompts = _answer(monkeypatch, _fail_prompt)

    assert protocol_apply_command() != 0

    captured = capsys.readouterr()
    assert "needs an operator at a terminal" in captured.err
    assert prompts == []
    assert state["path"].read_text(encoding="utf-8") == state["original"]
    assert _backups(state["path"]) == []
    assert read_protocol_proposal(str(state["project"])) is not None


def test_non_terminal_output_is_refused_via_cli():
    result = CliRunner().invoke(app, ["apply"])
    assert result.exit_code != 0
    assert "needs an operator at a terminal" in result.output


def test_no_proposal_reports_and_exits_nonzero(tmp_path, monkeypatch, capsys):
    state = _setup(tmp_path, monkeypatch)
    pending = {PROTOCOL_PROPOSAL_KEY: state["proposal"]}
    del pending[PROTOCOL_PROPOSAL_KEY]
    state["manager"].update_decision(
        state["session"].session_id, "pending_decisions", {}
    )
    _terminal(monkeypatch)
    _answer(monkeypatch, _fail_prompt)

    assert protocol_apply_command() != 0

    captured = capsys.readouterr()
    assert "No pending protocol proposal" in captured.err
    assert state["path"].read_text(encoding="utf-8") == state["original"]
    assert _backups(state["path"]) == []


def test_stale_etag_writes_nothing_and_keeps_proposal(tmp_path, monkeypatch, capsys):
    state = _setup(tmp_path, monkeypatch, etag_override="stale-etag")
    _terminal(monkeypatch)
    _answer(monkeypatch, _fail_prompt)

    assert protocol_apply_command() != 0

    captured = capsys.readouterr()
    assert "stale" in captured.err.lower()
    assert state["path"].read_text(encoding="utf-8") == state["original"]
    assert _backups(state["path"]) == []
    assert read_protocol_proposal(str(state["project"])) is not None


def test_invalid_preview_reasons_are_printed_and_nothing_written(
    tmp_path, monkeypatch, capsys
):
    validator = yaml.safe_load(REPO_PROTOCOL.read_text(encoding="utf-8"))["validators"][0]
    state = _setup(
        tmp_path,
        monkeypatch,
        edits=[{"validator_id": validator["validator_id"], "severity_cap": "not-a-severity"}],
    )
    _terminal(monkeypatch)
    _answer(monkeypatch, _fail_prompt)

    assert protocol_apply_command() != 0

    captured = capsys.readouterr()
    assert "invalid" in captured.err.lower()
    assert "not-a-severity" in captured.err
    assert state["path"].read_text(encoding="utf-8") == state["original"]
    assert _backups(state["path"]) == []
    assert read_protocol_proposal(str(state["project"])) is not None


def test_unapplicable_edit_is_refused_and_nothing_written(
    tmp_path, monkeypatch, capsys
):
    state = _setup(
        tmp_path,
        monkeypatch,
        edits=[{"validator_id": "missing-validator", "phase": "post_execute"}],
    )
    _terminal(monkeypatch)
    _answer(monkeypatch, _fail_prompt)

    assert protocol_apply_command() != 0

    captured = capsys.readouterr()
    assert "missing-validator" in captured.err
    assert state["path"].read_text(encoding="utf-8") == state["original"]
    assert _backups(state["path"]) == []
    assert read_protocol_proposal(str(state["project"])) is not None


@pytest.mark.parametrize("answer", ["n", "", EOFError(), KeyboardInterrupt()])
def test_decline_eof_or_interrupt_writes_nothing(
    tmp_path, monkeypatch, capsys, answer
):
    state = _setup(tmp_path, monkeypatch)
    _terminal(monkeypatch)
    prompts = _answer(monkeypatch, answer)

    assert protocol_apply_command() != 0

    assert prompts == ["Apply this change? [y/N] "]
    captured = capsys.readouterr()
    assert "justification" in captured.out.lower() or JUSTIFICATION in captured.out
    assert state["path"].read_text(encoding="utf-8") == state["original"]
    assert _backups(state["path"]) == []
    assert read_protocol_proposal(str(state["project"])) is not None


def test_confirmed_apply_backs_up_writes_and_consumes_exact_proposal(
    tmp_path, monkeypatch, capsys
):
    state = _setup(tmp_path, monkeypatch)
    _terminal(monkeypatch)
    prompts = _answer(monkeypatch, "y")

    assert protocol_apply_command() == 0

    assert prompts == ["Apply this change? [y/N] "]
    captured = capsys.readouterr()
    assert JUSTIFICATION in captured.out
    for ref in EVIDENCE:
        assert ref in captured.out
    assert "--- .snodo/protocol.yml" in captured.out
    assert "+++ .snodo/protocol.yml" in captured.out
    assert "post_execute" in captured.out

    backups = _backups(state["path"])
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == state["original"]
    assert backups[0].name in captured.out

    saved = state["path"].read_text(encoding="utf-8")
    validator = yaml.safe_load(saved)["validators"][0]
    assert validator["evaluation_phase"] == "post_execute"
    assert hashlib.sha256(state["path"].read_bytes()).hexdigest() != state["etag"]
    assert read_protocol_proposal(str(state["project"])) is None


@pytest.mark.parametrize("error", [ProtocolWriteError("Protocol file could not be saved."), ProtocolEtagMismatch("Protocol file changed on disk.")])
def test_failed_write_keeps_proposal_and_reports_existing_backup(
    tmp_path, monkeypatch, capsys, error
):
    state = _setup(tmp_path, monkeypatch)

    def fail_write(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(protocol_apply, "write_protocol", fail_write)
    _terminal(monkeypatch)
    _answer(monkeypatch, "y")

    assert protocol_apply_command() != 0

    captured = capsys.readouterr()
    backups = _backups(state["path"])
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == state["original"]
    assert backups[0].name in captured.err
    assert "backup exists" in captured.err.lower()
    assert "proposal was kept" in captured.err
    assert state["path"].read_text(encoding="utf-8") == state["original"]
    assert read_protocol_proposal(str(state["project"])) is not None


def test_no_registered_mcp_tool_applies_a_protocol_edit():
    apply_tools = [name for name in TOOL_REGISTRY if "apply" in name.lower()]
    assert apply_tools == []
    assert "protocol_apply" not in TOOL_REGISTRY


def test_unknown_check_key_is_refused_without_writing(tmp_path, monkeypatch, capsys):
    validator = yaml.safe_load(REPO_PROTOCOL.read_text(encoding="utf-8"))["validators"][0]
    state = _setup(tmp_path, monkeypatch, edits=[{"validator_id": validator["validator_id"], "unknown_field": 4}])
    _terminal(monkeypatch)
    _answer(monkeypatch, _fail_prompt)

    assert protocol_apply_command() != 0
    error = capsys.readouterr().err
    assert "unknown_field" in error and "supported keys" in error
    assert state["path"].read_text(encoding="utf-8") == state["original"]
    assert _backups(state["path"]) == []
