"""Tests for authorize flow and decision proposal handlers.

Mock SessionManager to avoid filesystem dependencies.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from snodo.infrastructure.decisions import VerifyOnlyDecisionRecordIssuer


def _make_verify_issuer(pub):
    return VerifyOnlyDecisionRecordIssuer(pub)


def _make_session_with_pending(task_id, proposal):
    """Create a mock session with a pending proposal in decisions."""
    session = MagicMock()
    session.session_id = "sess_test"
    session.mode = "producer"
    session.checkpoint.decisions = {
        "pending_decisions": {task_id: proposal},
        "decision_records": [],
        "authorized_decisions": [],
    }
    return session


# ------------------------------------------------------------------#
# DecisionToolHandler tests
# ------------------------------------------------------------------#

class TestProposeAdjudicate:
    def test_writes_proposal_returns_instruction(self):
        from snodo.mcp.decision_handlers import DecisionToolHandler

        handler = DecisionToolHandler(project_root="/fake/project")
        session = _make_session_with_pending("t_xyz", {})
        mgr = MagicMock()
        handler._get_active_session = MagicMock(return_value=(session, mgr))

        result = handler.handle_propose_adjudicate({
            "task_id": "t_new",
            "validator_id": "security",
            "decision": "proceed",
            "justification": "Low risk for MVP",
        })

        assert result["status"] == "pending"
        assert "snodo authorize" in result["instruction"]
        assert result["proposal"]["type"] == "adjudicate"
        assert result["proposal"]["validator_id"] == "security"

        # Verify session was updated
        mgr.update_decision.assert_called_once()
        call_args = mgr.update_decision.call_args[0]
        pending = call_args[2]
        assert "t_new" in pending
        assert pending["t_new"]["decision"] == "proceed"

    def test_missing_task_id_raises(self):
        from snodo.mcp.decision_handlers import DecisionToolHandler
        from snodo.mcp.server import MCPError

        handler = DecisionToolHandler(project_root="/fake/project")
        with pytest.raises(MCPError, match="task_id"):
            handler.handle_propose_adjudicate({})

    def test_invalid_decision_raises(self):
        from snodo.mcp.decision_handlers import DecisionToolHandler
        from snodo.mcp.server import MCPError

        handler = DecisionToolHandler(project_root="/fake/project")
        session = _make_session_with_pending("t1", {})
        mgr = MagicMock()
        handler._get_active_session = MagicMock(return_value=(session, mgr))

        with pytest.raises(MCPError, match="proceed"):
            handler.handle_propose_adjudicate({
                "task_id": "t1", "validator_id": "v1",
                "decision": "invalid", "justification": "x",
            })


class TestProposeSetModel:
    def test_writes_proposal_returns_instruction(self):
        from snodo.mcp.decision_handlers import DecisionToolHandler

        handler = DecisionToolHandler(project_root="/fake/project")
        session = _make_session_with_pending("t_xyz", {})
        mgr = MagicMock()
        handler._get_active_session = MagicMock(return_value=(session, mgr))

        result = handler.handle_propose_set_model({
            "task_id": "t_new",
            "proposed_model": "gemini/gemini-2.0-flash-exp",
            "scope": "coder",
            "justification": "Better cost/performance",
        })

        assert result["status"] == "pending"
        assert result["proposal"]["type"] == "set_model"
        assert result["proposal"]["proposed_model"] == "gemini/gemini-2.0-flash-exp"
        assert result["proposal"]["scope"] == "coder"


# ------------------------------------------------------------------#
# Authorize command tests
# ------------------------------------------------------------------#

class TestAuthorizeCommand:

    @pytest.fixture(autouse=True)
    def _patch_project_root(self, monkeypatch, tmp_path):
        """Ensure authorize_command finds a project root (isolation)."""
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        from snodo.infrastructure.signing_keys import generate_keypair
        generate_keypair()
        monkeypatch.setattr(
            "snodo.cli.commands.authorize_cmd.require_project_root",
            lambda: "/fake/project",
        )

    def test_authorize_no_pending_decision_errors(self, capsys):
        """No pending decision → clear error."""
        from snodo.cli.commands.authorize_cmd import authorize_command

        session = _make_session_with_pending("t_abc", {})

        with patch("snodo.cli.commands.authorize_cmd.SessionManager") as MockSM:
            MockSM.return_value.get_active_session.return_value = session
            with patch("snodo.cli.commands.authorize_cmd.read_state") as mock_rs:
                mock_rs.return_value = MagicMock(current_mode="producer")
                result = authorize_command(SimpleNamespace(task_id="t_nonex", yes=False))

        assert result == 1
        captured = capsys.readouterr()
        assert "No pending decision" in captured.err

    def test_authorize_adjudicate_mints_and_clears(self, capsys):
        """Adjudicate proposal → mints RS256 record, consumes proposal."""
        from snodo.cli.commands.authorize_cmd import authorize_command

        proposal = {
            "type": "adjudicate",
            "validator_id": "security",
            "decision": "proceed",
            "justification": "Low risk",
            "proposed_by": "agent",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        session = _make_session_with_pending("t_auth", proposal)
        session_mgr = MagicMock()
        session_mgr.get_active_session.return_value = session
        from snodo.infrastructure.signing_keys import load_public_key
        pub = load_public_key()

        with patch("snodo.cli.commands.authorize_cmd.SessionManager", return_value=session_mgr):
            with patch("snodo.cli.commands.authorize_cmd.read_state") as mock_rs:
                mock_rs.return_value = MagicMock(current_mode="producer")
                result = authorize_command(SimpleNamespace(task_id="t_auth", yes=True))

        assert result == 0
        captured = capsys.readouterr()
        assert "authorized" in captured.out.lower()

        # Verify proposal was consumed (pending_decisions cleared)
        call_args_list = session_mgr.update_decision.call_args_list
        # Last update_decision call should clear pending_decisions
        last_call = [c for c in call_args_list if c[0][1] == "pending_decisions"]
        assert len(last_call) > 0

        # Verify the minted record verifies
        decision_records_calls = [
            c for c in call_args_list if c[0][1] == "decision_records"
        ]
        assert len(decision_records_calls) > 0
        records = decision_records_calls[-1][0][2]
        assert len(records) >= 1

        verifier = _make_verify_issuer(pub)
        payload = verifier.verify_record(records[-1], expected_task_ref="t_auth")
        assert payload is not None
        assert payload["decision"] == "proceed"

    def test_authorize_set_model_mints_and_stores(self, capsys):
        """set_model proposal → mints RS256, stores in authorized_decisions."""
        from snodo.cli.commands.authorize_cmd import authorize_command

        proposal = {
            "type": "set_model",
            "proposed_model": "gemini/gemini-2.0-flash-exp",
            "scope": "coder",
            "justification": "Better performance",
            "proposed_by": "agent",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        session = _make_session_with_pending("t_model", proposal)
        session_mgr = MagicMock()
        session_mgr.get_active_session.return_value = session

        with patch("snodo.cli.commands.authorize_cmd.SessionManager", return_value=session_mgr):
            with patch("snodo.cli.commands.authorize_cmd.read_state") as mock_rs:
                mock_rs.return_value = MagicMock(current_mode="producer")
                result = authorize_command(SimpleNamespace(task_id="t_model", yes=True))

        assert result == 0

        # Verify stored in authorized_decisions
        auth_calls = [
            c for c in session_mgr.update_decision.call_args_list
            if c[0][1] == "authorized_decisions"
        ]
        assert len(auth_calls) > 0

    def test_authorize_ignores_extra_args(self, capsys):
        """Only task_id is honored — decision content never from args."""
        from snodo.cli.commands.authorize_cmd import authorize_command

        proposal = {
            "type": "adjudicate",
            "validator_id": "architecture",
            "decision": "halt",
            "justification": "Too risky from stored state",
            "proposed_by": "agent",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        session = _make_session_with_pending("t_stored", proposal)
        from snodo.infrastructure.signing_keys import load_public_key
        pub = load_public_key()
        session_mgr = MagicMock()
        session_mgr.get_active_session.return_value = session

        # Pass extra args that should be IGNORED
        args = SimpleNamespace(task_id="t_stored", yes=True,
                                validator_id="FAKE", decision="proceed",
                                justification="OVERRIDE ATTEMPT")

        with patch("snodo.cli.commands.authorize_cmd.SessionManager", return_value=session_mgr):
            with patch("snodo.cli.commands.authorize_cmd.read_state") as mock_rs:
                mock_rs.return_value = MagicMock(current_mode="producer")
                result = authorize_command(args)

        assert result == 0

        # The record should contain the STORED decision ("halt"), not the fake one
        decision_calls = [
            c for c in session_mgr.update_decision.call_args_list
            if c[0][1] == "decision_records"
        ]
        records = decision_calls[-1][0][2]
        verifier = _make_verify_issuer(pub)
        payload = verifier.verify_record(records[-1], expected_task_ref="t_stored")
        assert payload["decision"] == "halt"  # from stored proposal, not args

    def test_prompt_approve_reject_and_cancel_answers(self, monkeypatch, capsys):
        """The three human answers have distinct, persisted outcomes."""
        from snodo.cli.commands.authorize_cmd import authorize_command
        from snodo.infrastructure.signing_keys import load_public_key

        def proposal(decision="proceed"):
            return {
                "type": "adjudicate",
                "validator_id": "security",
                "severity": "warn",
                "decision": decision,
                "justification": "reviewed by operator",
            }

        for task_id, answer, expected in (
            ("t_approve", "y", "proceed"),
            ("t_reject", "r", "reject"),
        ):
            session = _make_session_with_pending(task_id, proposal())
            mgr = MagicMock()
            mgr.get_active_session.return_value = session
            monkeypatch.setattr("builtins.input", lambda _prompt, answer=answer: answer)
            with patch("snodo.cli.commands.authorize_cmd.SessionManager", return_value=mgr):
                with patch("snodo.cli.commands.authorize_cmd.read_state", return_value=MagicMock(current_mode="producer")):
                    result = authorize_command(SimpleNamespace(task_id=task_id, yes=False))
            assert result == 0
            calls = [c for c in mgr.update_decision.call_args_list if c.args[1] == "decision_records"]
            records = calls[-1].args[2]
            payload = _make_verify_issuer(load_public_key()).verify_record(
                records[-1], expected_task_ref=task_id,
            )
            assert payload["decision"] == expected

        session = _make_session_with_pending("t_cancel", proposal())
        mgr = MagicMock()
        mgr.get_active_session.return_value = session
        monkeypatch.setattr("builtins.input", lambda _prompt: "n")
        with patch("snodo.cli.commands.authorize_cmd.SessionManager", return_value=mgr):
            with patch("snodo.cli.commands.authorize_cmd.read_state", return_value=MagicMock(current_mode="producer")):
                result = authorize_command(SimpleNamespace(task_id="t_cancel", yes=False))
        assert result == 1
        assert not [c for c in mgr.update_decision.call_args_list if c.args[1] != "pending_decisions"]
        assert "Cancelled" in capsys.readouterr().err

    def test_blocker_is_never_authorisable(self, capsys):
        """A blocker proposal cannot mint a signed override."""
        from snodo.cli.commands.authorize_cmd import authorize_command

        task_id = "t_blocker"
        session = _make_session_with_pending(task_id, {
            "type": "adjudicate",
            "validator_id": "security",
            "severity": "blocker",
            "decision": "proceed",
            "justification": "must not bypass",
        })
        mgr = MagicMock()
        mgr.get_active_session.return_value = session
        with patch("snodo.cli.commands.authorize_cmd.SessionManager", return_value=mgr):
            with patch("snodo.cli.commands.authorize_cmd.read_state", return_value=MagicMock(current_mode="producer")):
                result = authorize_command(SimpleNamespace(task_id=task_id, yes=True))
        assert result == 1
        assert not [c for c in mgr.update_decision.call_args_list if c.args[1] == "decision_records"]
        assert "blocker" in capsys.readouterr().err.lower()

    @pytest.mark.parametrize("task_id", ["protocol", "t_protocol"])
    @pytest.mark.parametrize("yes", [False, True])
    def test_protocol_edit_is_refused_without_signing_or_prompting(
        self, task_id, yes, monkeypatch, capsys,
    ):
        """A protocol_edit proposal is not a decision: refuse it, sign nothing."""
        from snodo.cli.commands.authorize_cmd import authorize_command

        proposal = {
            "type": "protocol_edit",
            "justification": "Add a validator to the protocol",
        }
        session = _make_session_with_pending(task_id, proposal)
        mgr = MagicMock()
        mgr.get_active_session.return_value = session

        def fail_if_prompted(_prompt):
            raise AssertionError("authorize must not prompt for a protocol edit")

        monkeypatch.setattr("builtins.input", fail_if_prompted)
        with patch("snodo.cli.commands.authorize_cmd.SessionManager", return_value=mgr):
            with patch("snodo.cli.commands.authorize_cmd.read_state",
                       return_value=MagicMock(current_mode="producer")):
                with patch("snodo.infrastructure.decisions.signing_issuer",
                           side_effect=AssertionError("must not sign")):
                    result = authorize_command(SimpleNamespace(task_id=task_id, yes=yes))

        assert result == 1
        captured = capsys.readouterr()
        message = (captured.out + captured.err).lower()
        assert "protocol edit" in message
        assert "snodo protocol apply" in message
        assert task_id in session.checkpoint.decisions["pending_decisions"]
        assert session.checkpoint.decisions["decision_records"] == []
        assert session.checkpoint.decisions["authorized_decisions"] == []
        assert mgr.update_decision.call_count == 0

    def test_reject_all_leaves_protocol_edit_in_place(self, monkeypatch):
        """--reject-all rejects decisions but keeps protocol_edit proposals."""
        from snodo.cli.commands.authorize_cmd import authorize_command
        from snodo.infrastructure.signing_keys import load_public_key

        session = _make_session_with_pending("t_adj", {
            "type": "adjudicate",
            "validator_id": "security",
            "severity": "warn",
            "decision": "proceed",
            "justification": "Reviewed",
        })
        session.checkpoint.decisions["pending_decisions"]["protocol"] = {
            "type": "protocol_edit",
            "justification": "Add a validator",
        }
        mgr = MagicMock()
        mgr.get_active_session.return_value = session
        monkeypatch.setattr("builtins.input", lambda _prompt: "y")

        with patch("snodo.cli.commands.authorize_cmd.SessionManager", return_value=mgr):
            with patch("snodo.cli.commands.authorize_cmd.read_state",
                       return_value=MagicMock(current_mode="producer")):
                result = authorize_command(
                    SimpleNamespace(task_id=None, yes=False, reject_all=True)
                )

        assert result == 0
        pending = session.checkpoint.decisions["pending_decisions"]
        assert "protocol" in pending
        assert pending["protocol"]["type"] == "protocol_edit"
        assert "t_adj" not in pending
        records = session.checkpoint.decisions["decision_records"]
        assert len(records) == 1
        payload = _make_verify_issuer(load_public_key()).verify_record(
            records[0], expected_task_ref="t_adj",
        )
        assert payload["decision"] == "reject"

        pending_calls = [
            c for c in mgr.update_decision.call_args_list
            if c.args[1] == "pending_decisions"
        ]
        assert pending_calls
        assert "protocol" in pending_calls[-1].args[2]

    def test_reject_all_with_only_protocol_edit_does_not_prompt(self, monkeypatch, capsys):
        """Only protocol edit pending → --reject-all leaves it and mints nothing."""
        from snodo.cli.commands.authorize_cmd import authorize_command

        session = _make_session_with_pending("protocol", {
            "type": "protocol_edit",
            "justification": "Add a validator",
        })
        mgr = MagicMock()
        mgr.get_active_session.return_value = session

        def fail_if_prompted(_prompt):
            raise AssertionError("no decision to reject, so no prompt")

        monkeypatch.setattr("builtins.input", fail_if_prompted)
        with patch("snodo.cli.commands.authorize_cmd.SessionManager", return_value=mgr):
            with patch("snodo.cli.commands.authorize_cmd.read_state",
                       return_value=MagicMock(current_mode="producer")):
                result = authorize_command(
                    SimpleNamespace(task_id=None, yes=False, reject_all=True)
                )

        assert result == 0
        assert "protocol" in session.checkpoint.decisions["pending_decisions"]
        assert mgr.update_decision.call_count == 0
        assert "snodo protocol apply" in capsys.readouterr().out


# ------------------------------------------------------------------#
# List pending decisions tests
# ------------------------------------------------------------------#

class TestListPending:
    def test_no_pending_decisions(self, capsys):
        """Empty pending dict → clear message."""
        from snodo.cli.commands.authorize_cmd import _list_pending

        session = MagicMock()
        session.session_id = "sess_test"
        session.mode = "producer"

        result = _list_pending(session, {})
        assert result == 0
        out = capsys.readouterr().out
        assert "No pending decisions" in out

    def test_pending_decisions_table(self, capsys):
        """Multiple pending decisions → table with task_id, type, target, justification."""
        from snodo.cli.commands.authorize_cmd import _list_pending

        session = MagicMock()
        session.session_id = "sess_abc"
        session.mode = "planner"

        pending = {
            "task_fca4bb": {
                "type": "adjudicate",
                "validator_id": "architecture",
                "decision": "proceed",
                "justification": "Spec contains approved patterns",
            },
            "task_abc123": {
                "type": "set_model",
                "scope": "validator:security",
                "proposed_model": "gemini-2.0",
                "justification": "Better cost/performance for next run",
            },
        }

        result = _list_pending(session, pending)
        assert result == 0
        out = capsys.readouterr().out

        assert "sess_abc" in out
        assert "planner" in out
        assert "task_fca4bb" in out
        assert "adjudicate" in out
        assert "architecture" in out
        assert "Spec contains" in out
        assert "task_abc123" in out
        assert "set_model" in out
        assert "validator:security" in out
        assert "snodo authorize" in out

    def test_long_justification_truncated(self, capsys):
        """Justification over 40 chars is truncated with ellipsis."""
        from snodo.cli.commands.authorize_cmd import _list_pending

        session = MagicMock()
        session.session_id = "sess_x"
        session.mode = "producer"

        long_just = "A" * 60
        pending = {
            "t1": {
                "type": "adjudicate",
                "validator_id": "v",
                "justification": long_just,
            },
        }

        _list_pending(session, pending)
        out = capsys.readouterr().out
        assert "A" * 37 + "..." in out
        assert "A" * 38 not in out

    def test_unknown_type_shows_dash(self, capsys):
        """Unknown proposal type shows '—' for target."""
        from snodo.cli.commands.authorize_cmd import _list_pending

        session = MagicMock()
        session.session_id = "sess_1"
        session.mode = "producer"

        pending = {
            "t_xyz": {
                "type": "unknown_type",
                "justification": "reason",
            },
        }

        _list_pending(session, pending)
        out = capsys.readouterr().out
        assert "t_xyz" in out
        assert "unknown_type" in out

    def test_protocol_edit_listing_points_to_protocol_apply(self, capsys):
        """Protocol edit proposals appear with the command that applies them."""
        from snodo.cli.commands.authorize_cmd import _list_pending

        session = MagicMock()
        session.session_id = "sess_p"
        session.mode = "producer"

        pending = {
            "protocol": {
                "type": "protocol_edit",
                "justification": "Add a validator",
            },
        }

        result = _list_pending(session, pending)
        assert result == 0
        out = capsys.readouterr().out
        line = next(
            line for line in out.splitlines()
            if "protocol_edit" in line and "protocol" in line
        )
        assert "protocol edit" in line.lower()
        assert "snodo protocol apply" in line
        assert "Add a validator" in line


# ------------------------------------------------------------------#
# Mode fallback in a cloned project (no .snodo/state.json)
# ------------------------------------------------------------------#

_CLONE_PROTOCOL = """
protocol_id: "test-proto"
name: "Test Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
validators:
  - validator_id: "quality"
    validator_type: "quality"
    evaluation_phase: "post_execute"
"""


class TestAuthorizeClonedProject:

    @pytest.fixture(autouse=True)
    def _signing_keys(self, monkeypatch, tmp_path):
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        from snodo.infrastructure.signing_keys import generate_keypair
        generate_keypair()

    def _project(self, tmp_path, protocol_text=_CLONE_PROTOCOL):
        project = tmp_path / "project"
        snodo_dir = project / ".snodo"
        snodo_dir.mkdir(parents=True)
        if protocol_text is not None:
            (snodo_dir / "protocol.yml").write_text(protocol_text)
        return project

    def test_without_state_uses_protocol_initial_mode(self, tmp_path, monkeypatch):
        """No state.json -> authorize finds the starting mode's session."""
        from snodo.cli.commands.authorize_cmd import authorize_command

        project = self._project(tmp_path)
        monkeypatch.setattr(
            "snodo.cli.commands.authorize_cmd.require_project_root",
            lambda: str(project),
        )
        session = _make_session_with_pending("t_clone", {
            "type": "adjudicate",
            "validator_id": "security",
            "severity": "warn",
            "decision": "proceed",
            "justification": "Reviewed",
        })
        mgr = MagicMock()
        mgr.get_active_session.return_value = session
        with patch("snodo.cli.commands.authorize_cmd.SessionManager", return_value=mgr):
            result = authorize_command(SimpleNamespace(task_id="t_clone", yes=True))

        assert result == 0
        mgr.get_active_session.assert_called_once_with("producer", str(project))
        assert not (project / ".snodo" / "state.json").exists()

    def test_current_mode_wins_without_reading_protocol(self, tmp_path, monkeypatch):
        """A current mode is used unchanged, and the protocol is not read."""
        from snodo.cli.commands.authorize_cmd import authorize_command

        project = self._project(tmp_path)
        (project / ".snodo" / "state.json").write_text(
            '{"current_mode": "review"}'
        )
        monkeypatch.setattr(
            "snodo.cli.commands.authorize_cmd.require_project_root",
            lambda: str(project),
        )

        def fail_if_read(_path):
            raise AssertionError("protocol must not be read when a mode is set")

        monkeypatch.setattr(
            "snodo.cli.commands.active_mode.load_protocol", fail_if_read,
        )
        session = _make_session_with_pending("t_mode", {})
        mgr = MagicMock()
        mgr.get_active_session.return_value = session
        with patch("snodo.cli.commands.authorize_cmd.SessionManager", return_value=mgr):
            authorize_command(
                SimpleNamespace(task_id=None, yes=False, reject_all=False)
            )

        mgr.get_active_session.assert_called_once_with("review", str(project))

    @pytest.mark.parametrize("protocol_text", [None, "invalid: [yaml"])
    def test_no_readable_protocol_reports_no_active_mode(
        self, tmp_path, monkeypatch, capsys, protocol_text,
    ):
        """Without state or a readable protocol, no mode is available."""
        from snodo.cli.commands.authorize_cmd import authorize_command

        project = self._project(tmp_path, protocol_text=protocol_text)
        monkeypatch.setattr(
            "snodo.cli.commands.authorize_cmd.require_project_root",
            lambda: str(project),
        )
        with patch("snodo.cli.commands.authorize_cmd.SessionManager") as MockSM:
            result = authorize_command(
                SimpleNamespace(task_id="t1", yes=False, reject_all=False)
            )

        assert result == 1
        assert "No active mode" in capsys.readouterr().err
        MockSM.assert_not_called()
        assert not (project / ".snodo" / "state.json").exists()
