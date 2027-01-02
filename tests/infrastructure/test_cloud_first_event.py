import json
from contextlib import nullcontext
from types import SimpleNamespace


from snodo.infrastructure import cloud_sync as cloud_sync_module
from snodo.infrastructure.audit import AuditLog
from snodo.infrastructure.cloud_sync import CloudSyncDispatcher, CloudSyncState
from snodo.infrastructure.cloud_sync_reset import reset_all_cursors


PROJECT_ID = "local:cloud-first-event"
SESSION_ID = "sess-cloud-first-event"


class CloudStandIn:
    def __init__(self):
        self.batches = []

    def post(self, _session_id, _project_root, batch, *_args, **_kwargs):
        self.batches.append([event.sequence for event in batch])
        return "delivered", "HTTP 200", 200


def make_environment(tmp_path, monkeypatch):
    root = tmp_path / "project"
    audit = AuditLog(str(root / ".snodo" / "audit.log"), project_id=PROJECT_ID)
    state_path = tmp_path / "cloud_sync.json"
    monkeypatch.setattr(cloud_sync_module, "resolve_home", lambda: tmp_path)
    dispatcher = CloudSyncDispatcher()
    cloud = CloudStandIn()
    monkeypatch.setattr(dispatcher, "_post_batch", cloud.post)
    return root, audit, state_path, dispatcher, cloud


def append_events(audit, count):
    for _ in range(count):
        audit.append_event("session_started", {"session_id": SESSION_ID})


def sync(dispatcher, root, audit):
    return dispatcher.sync(
        SESSION_ID, str(root), audit, "key", "https://cloud.example",
    )


def test_first_sync_sends_event_zero_then_only_new_events(tmp_path, monkeypatch):
    root, audit, _state_path, dispatcher, cloud = make_environment(tmp_path, monkeypatch)
    append_events(audit, 1)

    first = audit.events[0]
    assert first.sequence == 0
    assert first.previous_hash == "0" * 64
    assert sync(dispatcher, root, audit)["synced"] == 1
    assert cloud.batches == [[0]]

    append_events(audit, 1)
    assert sync(dispatcher, root, audit)["synced"] == 1
    assert cloud.batches == [[0], [1]]


def test_multi_event_first_batch_still_sends_only_new_events(tmp_path, monkeypatch):
    root, audit, _state_path, dispatcher, cloud = make_environment(tmp_path, monkeypatch)
    append_events(audit, 2)

    assert sync(dispatcher, root, audit)["synced"] == 2
    assert cloud.batches == [[0, 1]]
    assert CloudSyncState().get_sync_cursor(SESSION_ID) == 1

    append_events(audit, 1)
    assert sync(dispatcher, root, audit)["synced"] == 1
    assert cloud.batches == [[0, 1], [2]]


def test_legacy_stored_zero_sends_the_whole_log_once(tmp_path, monkeypatch):
    root, audit, state_path, dispatcher, cloud = make_environment(tmp_path, monkeypatch)
    append_events(audit, 2)
    state_path.write_text(json.dumps({SESSION_ID: {"last_synced_sequence": 0}}))

    assert sync(dispatcher, root, audit)["synced"] == 2
    assert cloud.batches == [[0, 1]]

    assert sync(dispatcher, root, audit)["synced"] == 0
    assert cloud.batches == [[0, 1]]


def test_higher_stored_cursor_is_not_rewound(tmp_path, monkeypatch):
    root, audit, state_path, dispatcher, cloud = make_environment(tmp_path, monkeypatch)
    append_events(audit, 2)
    state = CloudSyncState(state_path)
    state.advance_cursor(SESSION_ID, 1)

    assert sync(dispatcher, root, audit)["synced"] == 0
    assert cloud.batches == []
    assert state.get_cursor(SESSION_ID) == 1

    append_events(audit, 1)
    assert sync(dispatcher, root, audit)["synced"] == 1
    assert cloud.batches == [[2]]


def test_reset_sends_event_zero_again(tmp_path, monkeypatch):
    root, audit, state_path, dispatcher, cloud = make_environment(tmp_path, monkeypatch)
    append_events(audit, 2)
    assert sync(dispatcher, root, audit)["synced"] == 2
    state = CloudSyncState(state_path)
    assert state.get_sync_cursor(SESSION_ID) == 1

    reset_all_cursors(state_path)

    assert state.get_sync_cursor(SESSION_ID) == -1
    assert state.get_project_cursor(PROJECT_ID) == -1
    cloud.batches.clear()
    assert sync(dispatcher, root, audit)["synced"] == 2
    assert cloud.batches == [[0, 1]]


def test_status_counts_include_event_zero_and_never_display_minus_one(
    tmp_path, monkeypatch, capsys,
):
    from snodo.cli.commands.cloud_cmd import cloud_status_command
    from snodo.cli.commands.cloud_status import local_unsent_counts

    root, audit, state_path, _dispatcher, _cloud = make_environment(tmp_path, monkeypatch)
    append_events(audit, 3)
    project_key = CloudSyncState.project_cursor_id(PROJECT_ID)
    state_path.write_text(json.dumps({
        SESSION_ID: {"last_synced_sequence": 0},
        project_key: {"last_synced_sequence": 0},
    }))
    state = CloudSyncState(state_path)
    monkeypatch.setattr("snodo.paths.resolve_project_root", lambda: str(root))
    monkeypatch.setattr(cloud_sync_module, "CloudSyncState", lambda: state)
    monkeypatch.setattr("snodo.config.ConfigManager", lambda: SimpleNamespace(load=lambda: {"cloud": {}}))
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_oauth_store.load_oauth_state",
        lambda: SimpleNamespace(
            access_token="", refresh_token="", expires_at=None,
            has_refresh_token=lambda: False,
        ),
    )
    monkeypatch.setattr("snodo.cli.commands.cloud_status.cloud_url_status_lines", lambda _config: [])
    monkeypatch.setattr("snodo.cli.spinner.wave_while_silent", lambda _message: nullcontext())

    assert local_unsent_counts(state.get_summary())[SESSION_ID] == (3, 2)
    assert cloud_status_command() == 0
    output = capsys.readouterr().out
    assert "unsent=3 (local chain at 2)" in output
    assert "last_seq=none" in output
    assert "-1" not in output

    state.advance_cursor(SESSION_ID, 0)
    state.advance_project_cursor(PROJECT_ID, 0)
    assert local_unsent_counts(state.get_summary())[SESSION_ID] == (2, 2)
    assert cloud_status_command() == 0
    output = capsys.readouterr().out
    assert "unsent=2 (local chain at 2)" in output
    assert "last_seq=0" in output
    assert "-1" not in output

    reset_all_cursors(state_path)
    assert local_unsent_counts(state.get_summary())[SESSION_ID] == (3, 2)
    assert cloud_status_command() == 0
    output = capsys.readouterr().out
    assert "unsent=3 (local chain at 2)" in output
    assert "-1" not in output


def test_sessionless_sync_reports_only_events_after_project_cursor(
    tmp_path, monkeypatch, capsys,
):
    from snodo.cli.commands.cloud_cmd import cloud_sync_command

    root, audit, _state_path, dispatcher, _cloud = make_environment(tmp_path, monkeypatch)
    append_events(audit, 3)
    CloudSyncState().advance_project_cursor(PROJECT_ID, 1)

    skipped = dispatcher.sync("", str(root), audit, "key", "https://cloud.example")
    assert skipped["pending"] == 1

    monkeypatch.setattr(
        "snodo.config.ConfigManager",
        lambda: SimpleNamespace(load=lambda: {"cloud": {"api_key": "key"}}),
    )
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_credentials.safe_cloud_sync_credential",
        lambda _config: ("key", False),
    )
    monkeypatch.setattr(
        "snodo.infrastructure.paths.require_project_root", lambda: str(root),
    )
    monkeypatch.setattr(
        "snodo.infrastructure.session.SessionManager",
        lambda: SimpleNamespace(list_sessions=lambda project_root: []),
    )

    assert cloud_sync_command(sync_all=True) == 0
    output = capsys.readouterr().out
    assert "project (sessionless)  — skipped 1 event(s)" in output
    assert "skipped 3 event(s)" not in output
    assert "-1" not in output


def test_empty_audit_chain_has_no_local_head(tmp_path, monkeypatch):
    from snodo.cli.commands.cloud_status import local_unsent_counts

    root, _audit, _state_path, _dispatcher, _cloud = make_environment(tmp_path, monkeypatch)
    monkeypatch.setattr("snodo.paths.resolve_project_root", lambda: str(root))

    assert local_unsent_counts({}) == {}
