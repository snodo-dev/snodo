"""Manual cloud sync uses the same credentials as automatic sync."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from snodo.cli.commands.cloud_cmd import cloud_sync_command


@pytest.mark.parametrize("credential,oauth", [("oauth-secret", True), ("api-secret", False)])
@pytest.mark.parametrize("selection", ["all", "session", "active"])
def test_manual_sync_credentials(credential, oauth, selection, capsys):
    config = {"cloud": {"api_key": "" if oauth else credential}}
    session = SimpleNamespace(session_id="session-1", project_root="/fake/project")
    with (
        patch("snodo.config.ConfigManager") as manager,
        patch("snodo.infrastructure.cloud_credentials.safe_cloud_sync_credential", return_value=(credential, oauth)) as resolve,
        patch("snodo.infrastructure.paths.require_project_root", return_value="/fake/project"),
        patch("snodo.infrastructure.session.SessionManager") as sessions,
        patch("snodo.infrastructure.state.read_state", return_value=SimpleNamespace(current_mode="producer")),
        patch("snodo.infrastructure.audit.AuditLog"),
        patch("snodo.infrastructure.cloud_sync.CloudSyncDispatcher") as dispatcher,
        patch("snodo.infrastructure.cloud_liveness.request_liveness_push") as liveness,
    ):
        manager.return_value.load.return_value = config
        sessions.return_value.list_sessions.return_value = [session]
        sessions.return_value.load_session.return_value = session
        sessions.return_value.get_active_session.return_value = session
        dispatcher.return_value.sync.return_value = {"synced": 2, "failed": False}
        options = {"sync_all": selection == "all", "session_id": "session-1" if selection == "session" else ""}
        assert cloud_sync_command(**options, force=True, include_mock=True) == 0
        resolve.assert_called_once_with(config)
        call = dispatcher.return_value.sync.call_args
        assert call.args[3] == credential
        assert call.kwargs["oauth"] is oauth
        assert call.kwargs["config"] is config
        assert call.kwargs["force"] is True
        liveness.assert_called_once_with("session-1", "/fake/project", force=True, config=config, include_mock=True)
        if selection == "all":
            sessions.return_value.list_sessions.assert_called_once_with(project_root="/fake/project")
        elif selection == "session":
            sessions.return_value.load_session.assert_called_once_with("session-1")
        else:
            sessions.return_value.get_active_session.assert_called_once_with("producer", "/fake/project")
    output = capsys.readouterr()
    assert "Synced 2 events across 1 session(s)." in output.out
    assert credential not in output.out + output.err


def test_manual_sync_without_credentials(capsys):
    config = {"cloud": {}}
    with (
        patch("snodo.config.ConfigManager") as manager,
        patch("snodo.infrastructure.cloud_credentials.safe_cloud_sync_credential", return_value=(None, False)) as resolve,
        patch("snodo.infrastructure.cloud_sync.CloudSyncDispatcher") as dispatcher,
    ):
        manager.return_value.load.return_value = config
        assert cloud_sync_command() == 1
        resolve.assert_called_once_with(config)
        dispatcher.assert_not_called()
    output = capsys.readouterr()
    assert "Error: Not connected to snodo cloud." in output.err
    assert "snodo cloud login" in output.err
    assert "snodo cloud connect <api_key>" in output.err
    assert "oauth-secret" not in output.out + output.err
    assert "api-secret" not in output.out + output.err
