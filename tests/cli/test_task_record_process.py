"""Process identity on durable task run records."""

import json
from types import SimpleNamespace

from snodo.cli.commands.task_record import _record_task_start


def _read_state(tmp_path, task_id):
    return json.loads((tmp_path / ".snodo" / "tasks" / task_id / "state.json").read_text())


def _fake_process(create_time):
    return lambda pid: SimpleNamespace(create_time=lambda: create_time)


def test_new_task_record_records_process_identity(tmp_path, monkeypatch):
    monkeypatch.setattr("snodo.cli.commands.task_record.os.getpid", lambda: 4242)
    monkeypatch.setattr("psutil.Process", _fake_process(111.5))
    monkeypatch.setattr("snodo.cli.commands.task_record.socket.gethostname", lambda: "runner-host")

    _record_task_start(str(tmp_path), "task_alpha", "do the thing")

    state = _read_state(tmp_path, "task_alpha")
    assert state["pid"] == 4242
    assert state["process_started_at"] == 111.5
    assert state["process_host"] == "runner-host"


def test_unreadable_process_start_time_keeps_pid_only(tmp_path, monkeypatch):
    monkeypatch.setattr("snodo.cli.commands.task_record.os.getpid", lambda: 4242)

    def unreadable(pid):
        raise RuntimeError("cannot read process start time")

    monkeypatch.setattr("psutil.Process", unreadable)

    _record_task_start(str(tmp_path), "task_alpha", "do the thing")

    state = _read_state(tmp_path, "task_alpha")
    assert state["pid"] == 4242
    assert "process_started_at" not in state
    assert "process_host" not in state


def test_second_start_records_the_new_process(tmp_path, monkeypatch):
    monkeypatch.setattr("snodo.cli.commands.task_record.os.getpid", lambda: 1111)
    monkeypatch.setattr("psutil.Process", _fake_process(10.0))
    monkeypatch.setattr("snodo.cli.commands.task_record.socket.gethostname", lambda: "first-host")
    _record_task_start(str(tmp_path), "task_alpha", "first run")

    monkeypatch.setattr("snodo.cli.commands.task_record.os.getpid", lambda: 2222)
    monkeypatch.setattr("psutil.Process", _fake_process(20.0))
    monkeypatch.setattr("snodo.cli.commands.task_record.socket.gethostname", lambda: "second-host")
    _record_task_start(str(tmp_path), "task_alpha", "second run")

    state = _read_state(tmp_path, "task_alpha")
    assert state["pid"] == 2222
    assert state["process_started_at"] == 20.0
    assert state["process_host"] == "second-host"
    attempts = list((tmp_path / ".snodo" / "tasks" / "task_alpha" / "attempts").glob("*.json"))
    assert len(attempts) == 1
    archived = json.loads(attempts[0].read_text())
    assert archived["pid"] == 1111
    assert archived["process_started_at"] == 10.0
    assert archived["process_host"] == "first-host"


def test_second_start_with_unreadable_time_clears_old_identity(tmp_path, monkeypatch):
    monkeypatch.setattr("snodo.cli.commands.task_record.os.getpid", lambda: 1111)
    monkeypatch.setattr("psutil.Process", _fake_process(10.0))
    _record_task_start(str(tmp_path), "task_alpha", "first run")

    monkeypatch.setattr("snodo.cli.commands.task_record.os.getpid", lambda: 2222)

    def unreadable(pid):
        raise RuntimeError("cannot read process start time")

    monkeypatch.setattr("psutil.Process", unreadable)
    _record_task_start(str(tmp_path), "task_alpha", "second run")

    state = _read_state(tmp_path, "task_alpha")
    assert state["pid"] == 2222
    assert "process_started_at" not in state
    assert "process_host" not in state
