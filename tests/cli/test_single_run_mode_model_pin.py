"""Mode-pinned coder models reach the single-run and retry execution paths."""

from types import SimpleNamespace

from snodo.cli.commands.run_cmd import RunArgs, _retry_task, run_command
from snodo.compiler.models import Mode, Protocol, Validator
from snodo.infrastructure.session import SessionManager
from snodo.infrastructure.state import ProjectState, write_state


def _protocol(pin="pinned-model"):
    return Protocol(
        protocol_id="model-pin-test", name="Model pin test", version="1",
        modes=[Mode(
            mode_id="producer", name="Producer", tools=["edit"], validators=["check"],
            coder_config={"model": pin} if pin else {},
        )],
        validators=[Validator(validator_id="check", validator_type="security")],
        initial_mode="producer",
    )


def test_single_run_uses_mode_pin_for_banner_environment_and_graph(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: str(tmp_path))
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("snodo.cli.commands.run_cmd.load_protocol", lambda _path: _protocol())
    monkeypatch.setattr("snodo.cli.commands.run_cmd.ConfigManager", lambda: SimpleNamespace(
        get_coder_model=lambda: "user-model",
    ))
    monkeypatch.setattr("snodo.cli.commands.run_cmd._preflight_provider_credential", lambda model: (
        None if model == "pinned-model" else "wrong model"
    ))
    observed = {}

    class ProviderEnv:
        def __enter__(self):
            observed["environment"] = "pinned-model"
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr("snodo.cli.commands.run_cmd.provider_env", lambda model: (
        observed.update(environment=model) or ProviderEnv()
    ))
    monkeypatch.setattr("snodo.cli.commands.run_cmd._execute_task", lambda _a, _p, _t, model: (
        observed.update(graph=model) or 0
    ))

    result = run_command(RunArgs(description="run this", protocol=".snodo/protocol.yml", mock=True))

    assert result == 0
    assert observed == {"environment": "pinned-model", "graph": "pinned-model"}
    assert "Model: pinned-model" in capsys.readouterr().out


def test_retry_uses_mode_pin_for_environment_and_graph(tmp_path, monkeypatch, capsys):
    protocol = _protocol()
    mode = "producer"
    write_state(str(tmp_path), ProjectState(current_mode=mode))
    manager = SessionManager(sessions_dir=tmp_path / ".snodo" / "sessions")
    session = manager.create_session(mode, str(tmp_path))
    manager.update_decision(session.session_id, "task_failure", {
        "task-1": {
            "spec": "retry this", "branch": "task/task-1/retry", "attempt": 1,
            "failed_validators": [], "files_changed": [],
        },
    })
    monkeypatch.setattr("snodo.cli.commands.run_cmd.load_protocol", lambda _path: protocol)
    monkeypatch.setattr("snodo.cli.commands.run_cmd.ConfigManager", lambda: SimpleNamespace(
        get_coder_model=lambda: "user-model",
    ))
    observed = {}

    class ProviderEnv:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr("snodo.cli.commands.run_cmd.provider_env", lambda model: (
        observed.update(environment=model) or ProviderEnv()
    ))
    monkeypatch.setattr("snodo.cli.commands.run_cmd._execute_task", lambda _a, _p, _t, model: (
        observed.update(graph=model) or 0
    ))
    args = SimpleNamespace(protocol=".snodo/protocol.yml", model=None, mock=True)

    result = _retry_task(args, "task-1", str(tmp_path), manager)

    assert result == 0
    assert observed == {"environment": "pinned-model", "graph": "pinned-model"}
    assert "Model: pinned-model" in capsys.readouterr().out


def test_model_resolution_preserves_explicit_override_and_unpinned_fallback():
    from snodo.coder_model_selection import resolve_coder_model

    configured = SimpleNamespace(get_coder_model=lambda: "user-model")
    assert resolve_coder_model("cli-model", _protocol(), configured, "producer") == "cli-model"
    assert resolve_coder_model(None, _protocol(pin=None), configured, "producer") == "user-model"
