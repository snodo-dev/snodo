"""Mode fallback tests for ``snodo task show`` in a cloned project."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from snodo.infrastructure.state import ProjectState, write_state


_PROTOCOL = """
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


def _make_project(tmp_path, protocol_text=_PROTOCOL):
    project = tmp_path / "project"
    snodo_dir = project / ".snodo"
    snodo_dir.mkdir(parents=True)
    if protocol_text is not None:
        (snodo_dir / "protocol.yml").write_text(protocol_text)
    return project


def _session_for_mode(mode):
    session = MagicMock()
    session.session_id = "sess-1"
    session.mode = mode
    session.checkpoint.decisions = {
        "halt": {
            "t1": {
                "task_id": "t1",
                "final_decision": "blocker",
                "halt_type": "blocker",
                "phase": "execute",
                "reason": "Coder produced no file operations.",
            }
        }
    }
    return session


def _args(task_id="t1", json=False):
    return SimpleNamespace(
        task_id=task_id, json=json, diff=False, max_diff_lines=300,
    )


def test_without_state_uses_protocol_initial_mode(tmp_path, monkeypatch, capsys):
    """No state.json -> task show finds the starting mode's session."""
    from snodo.cli.commands.task_cmd import task_show_command

    project = _make_project(tmp_path)
    monkeypatch.setattr(
        "snodo.cli.commands.task_cmd.resolve_project_root", lambda: str(project)
    )
    mgr = MagicMock()
    mgr.get_active_session.return_value = _session_for_mode("producer")
    monkeypatch.setattr("snodo.infrastructure.session.SessionManager", lambda: mgr)

    result = task_show_command(_args())

    assert result == 0
    mgr.get_active_session.assert_called_once_with("producer", str(project))
    assert "Coder produced no file operations." in capsys.readouterr().out
    assert not (project / ".snodo" / "state.json").exists()


def test_current_mode_wins_without_reading_protocol(tmp_path, monkeypatch):
    """A current mode is used unchanged, and the protocol is not read."""
    from snodo.cli.commands.task_cmd import task_show_command

    project = _make_project(tmp_path)
    write_state(str(project), ProjectState(current_mode="review"))
    monkeypatch.setattr(
        "snodo.cli.commands.task_cmd.resolve_project_root", lambda: str(project)
    )

    def fail_if_read(_path):
        raise AssertionError("protocol must not be read when a mode is set")

    monkeypatch.setattr(
        "snodo.cli.commands.active_mode.load_protocol", fail_if_read
    )
    mgr = MagicMock()
    mgr.get_active_session.return_value = _session_for_mode("review")
    monkeypatch.setattr("snodo.infrastructure.session.SessionManager", lambda: mgr)

    result = task_show_command(_args())

    assert result == 0
    mgr.get_active_session.assert_called_once_with("review", str(project))


def test_no_readable_protocol_reports_no_active_mode(
    tmp_path, monkeypatch, capsys,
):
    """Without state or protocol, task show reports the mode error."""
    from snodo.cli.commands.task_cmd import task_show_command

    project = _make_project(tmp_path, protocol_text=None)
    monkeypatch.setattr(
        "snodo.cli.commands.task_cmd.resolve_project_root", lambda: str(project)
    )
    mgr = MagicMock()
    monkeypatch.setattr("snodo.infrastructure.session.SessionManager", lambda: mgr)

    result = task_show_command(_args())

    assert result == 1
    assert "No active mode" in capsys.readouterr().err
    mgr.get_active_session.assert_not_called()
    assert not (project / ".snodo" / "state.json").exists()


def test_no_active_mode_json_when_protocol_unreadable(
    tmp_path, monkeypatch, capsys,
):
    """JSON mode keeps the same no-active-mode error when protocol is bad."""
    from snodo.cli.commands.task_cmd import task_show_command

    project = _make_project(tmp_path, protocol_text="invalid: [yaml")
    monkeypatch.setattr(
        "snodo.cli.commands.task_cmd.resolve_project_root", lambda: str(project)
    )
    mgr = MagicMock()
    monkeypatch.setattr("snodo.infrastructure.session.SessionManager", lambda: mgr)

    result = task_show_command(_args(json=True))

    assert result == 1
    assert "No active mode" in capsys.readouterr().out
    mgr.get_active_session.assert_not_called()
