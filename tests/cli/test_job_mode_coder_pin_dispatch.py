"""Starting-mode coder-model pins survive CLI job dispatch boundaries."""
from types import SimpleNamespace

import pytest


class Protocol:
    initial_mode = "producer"

    def __init__(self, pinned):
        self.pinned = pinned

    def get_mode(self, mode):
        return SimpleNamespace(
            coder="opencode-cli",
            coder_config={"model": self.pinned} if self.pinned else {},
        ) if mode == "producer" else None


@pytest.mark.parametrize(
    ("cli_model", "pinned", "expected"),
    [(None, "mode-model", "mode-model"), ("cli-model", "mode-model", "cli-model"),
     (None, None, "configured-model")],
)
def test_background_submission_resolves_mode_model(
    tmp_path, monkeypatch, cli_model, pinned, expected
):
    from snodo.cli.commands import background_job

    protocol_path = tmp_path / "protocol.yml"
    protocol_path.write_text("name: test")
    submitted = {}

    class ConfigManager:
        def get_coder_model(self):
            return "configured-model"

        def load(self):
            return {}

    class JobManager:
        def __init__(self, root):
            pass

        def submit(self, task_args):
            submitted.update(task_args)
            return "j_test"

        def get_status(self, job_id):
            return {"task": {}}

    monkeypatch.setattr("snodo.jobs.JobManager", JobManager)
    monkeypatch.setattr("snodo.config.ConfigManager", ConfigManager)
    monkeypatch.setattr(background_job, "ConfigManager", ConfigManager)
    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: tmp_path)
    monkeypatch.setattr("snodo.infrastructure.state.read_state", lambda root: SimpleNamespace(current_mode="producer"))
    monkeypatch.setattr("snodo.config.provider_env", lambda model: _provider_env(ConfigManager()))
    monkeypatch.setattr("snodo.cli.commands.load_protocol", lambda path: Protocol(pinned))
    monkeypatch.setattr("snodo.coders.resolve_coder_name", lambda **kwargs: "opencode-cli")
    monkeypatch.setattr("snodo.infrastructure.cloud_credentials.cloud_sync_enabled", lambda config: False)

    args = SimpleNamespace(
        plan=None, description="task", protocol=str(protocol_path), model=cli_model,
        mode="producer", coder=None, mock=False, verbose=False, from_pr=None,
    )
    assert background_job._submit_background_job(args) == 0
    assert submitted["model"] == expected


def _provider_env(value=None):
    from contextlib import nullcontext
    return nullcontext(value)


@pytest.mark.parametrize(
    ("cli_model", "pinned", "expected"),
    [(None, "mode-model", "mode-model"), ("cli-model", "mode-model", "cli-model"),
     (None, None, "configured-model")],
)
def test_job_redispatch_resolves_mode_model(
    tmp_path, monkeypatch, cli_model, pinned, expected
):
    from snodo.cli.commands import job_cmd

    (tmp_path / "protocol.yml").write_text("name: test")
    executed = {}

    class ConfigManager:
        def get_coder_model(self):
            return "configured-model"

    class SessionManager:
        def __init__(self, **kwargs):
            pass

    monkeypatch.setattr("snodo.infrastructure.paths.require_project_root", lambda: tmp_path)
    monkeypatch.setattr("snodo.infrastructure.audit.get_audit_log", lambda **kwargs: object())
    monkeypatch.setattr("snodo.infrastructure.session.SessionManager", SessionManager)
    monkeypatch.setattr("snodo.project.get_project_id", lambda root: ("project", None))
    monkeypatch.setattr("snodo.config.ConfigManager", ConfigManager)
    monkeypatch.setattr("snodo.cli.commands.load_protocol", lambda path: Protocol(pinned))
    monkeypatch.setattr("snodo.infrastructure.state.read_state", lambda root: SimpleNamespace(current_mode="producer"))
    monkeypatch.setattr("snodo.config.provider_env", lambda model: _provider_env())
    monkeypatch.setattr("snodo.paths.derive_task_id", lambda description: "task-id")
    monkeypatch.setattr("snodo.cli.commands.run_cmd._execute_task", lambda args, protocol, task, model: executed.update(model=model, args=args) or 0)

    args = SimpleNamespace(protocol="protocol.yml", model=cli_model, mode="producer", description="task")
    assert job_cmd._dispatch_as_new_task(args, {"description": "task"}, "j_old") == 0
    assert executed["model"] == expected
    assert executed["args"].model == expected
