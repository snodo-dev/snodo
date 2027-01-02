"""Tests for snodo ready CLI command (snodo/cli/commands/ready_cmd.py).

FILE: tests/cli/test_ready_cmd.py (Fixes #216)

PROVES:
- 'snodo ready' formats human output with Method Scaffolding Readiness score and separated sections.
- '--mode' filters displayed findings while the readiness figure remains whole-protocol.
- '--json' emits structured output adhering to schema 'snodo.ready.v1'.
- Running 'snodo ready' appends a 'readiness_checked' audit event with cloud payload discipline.
- Alias 'snodo readiness' works identically to 'snodo ready'.
- Errors outside project root or on missing protocol fail with actionable messages.
"""

import json
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
import pytest
import typer
import yaml
from typer.testing import CliRunner

from snodo.cli.commands.ready_cmd import ready_command, register
from snodo.infrastructure.audit import AuditLog, reset_global_audit_log


@pytest.fixture
def git_project(tmp_path: Path, monkeypatch) -> Path:
    """Create an initialized git repo with .snodo directory and mock paths."""
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    (root / "README.md").write_text("# Test Project\n")
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "initial"], cwd=root, check=True)

    snodo_dir = root / ".snodo"
    snodo_dir.mkdir()

    protocol_data = {
        "protocol_id": "proto-readiness",
        "name": "Readiness Protocol",
        "version": "1.0.0",
        "initial_mode": "plan",
        "modes": [
            {
                "mode_id": "plan",
                "name": "Plan Mode",
                "validators": ["val_arch"],
            },
            {
                "mode_id": "build",
                "name": "Build Mode",
                "validators": ["val_quality"],
            },
        ],
        "validators": [
            {
                "validator_id": "val_arch",
                "validator_type": "architecture",
                "criteria": ["Check docs/decisions/"],
            },
            {
                "validator_id": "val_quality",
                "validator_type": "quality",
                "tooling": {"test_command": "pytest"},
            },
        ],
    }
    (snodo_dir / "protocol.yml").write_text(yaml.safe_dump(protocol_data))
    subprocess.run(["git", "add", ".snodo/protocol.yml"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "add protocol"], cwd=root, check=True)

    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: str(root))
    monkeypatch.setenv("SNODO_PROJECT_ROOT", str(root))
    return root


def test_ready_cmd_registration():
    """register() attaches 'ready' and 'readiness' commands to typer app."""
    app = typer.Typer()
    register(app)
    command_names = [cmd.name or cmd.callback.__name__ for cmd in app.registered_commands]
    assert "ready" in command_names
    assert "readiness" in command_names


def test_ready_cmd_human_output(git_project: Path, capsys):
    """'snodo ready' prints score, repository findings, and workstation status."""
    args = SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=False)
    exit_code = ready_command(args)

    assert exit_code == 0
    captured = capsys.readouterr()

    # Architecture decisions missing -> score < 100
    assert "Method Scaffolding Readiness:" in captured.out
    assert "Repository Readiness (Scored" in captured.out
    assert "Workstation Readiness (Reported" in captured.out
    assert "architecture" in captured.out.lower()
    assert "docs/decisions" in captured.out


def test_ready_reports_local_cloud_sync_issue(git_project: Path, capsys, monkeypatch):
    notice = "Cloud sync needs attention: session-a (1456 unsent, refused). Run `snodo cloud sync --all --force`."
    monkeypatch.setattr("snodo.cli.commands.cloud_status.sync_issue_notice", lambda: notice)
    assert ready_command(SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=True)) == 0
    data = json.loads(capsys.readouterr().out)
    finding = next(f for f in data["findings"] if f["id"] == "cloud_sync_attention")
    assert finding["severity"] == "warn"
    assert "session-a" in finding["finding"]
    assert "1456" in finding["finding"]
    assert "snodo cloud sync --all --force" in finding["remediation"]


def test_ready_omits_cloud_sync_finding_when_clean(git_project: Path, capsys, monkeypatch):
    monkeypatch.setattr("snodo.cli.commands.cloud_status.sync_issue_notice", lambda: None)
    assert ready_command(SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=True)) == 0
    data = json.loads(capsys.readouterr().out)
    assert not any(f["id"] == "cloud_sync_attention" for f in data["findings"])


@pytest.mark.parametrize("coder_subprocess", [True, False])
def test_ready_audit_path_in_coder_subprocess(git_project, monkeypatch, coder_subprocess):
    """Coder self-checks keep audit activity out of the project .snodo tree."""
    audit_path = git_project / ".snodo" / "audit.log"
    monkeypatch.setenv("SNODO_AUDIT_LOG", str(audit_path))
    if coder_subprocess:
        monkeypatch.setenv("SNODO_CODER_SUBPROCESS", "1")
    else:
        monkeypatch.delenv("SNODO_CODER_SUBPROCESS", raising=False)
    reset_global_audit_log()
    try:
        app = typer.Typer()
        register(app)
        result = CliRunner().invoke(app, ["ready", "--json"])
        assert result.exit_code == 0, result.output
        output = result.output
        assert '"ok": true' in output
        if coder_subprocess:
            assert not audit_path.exists()
        else:
            events = AuditLog(str(audit_path)).get_history()
            assert [event.event_type for event in events] == ["readiness_checked"]
    finally:
        reset_global_audit_log()


def test_ready_cmd_mode_filtering(git_project: Path, capsys):
    """'--mode build' filters displayed findings but keeps the whole-protocol readiness score."""
    args = SimpleNamespace(mode="build", protocol=".snodo/protocol.yml", json=False)
    exit_code = ready_command(args)

    assert exit_code == 0
    captured = capsys.readouterr()

    assert "Method Scaffolding Readiness:" in captured.out
    assert "Displaying findings for mode 'build'" in captured.out
    # 'val_arch' is in 'plan' mode only, so it should not appear in filtered repository findings
    assert "architecture_decisions" not in captured.out


def test_ready_cmd_json_output(git_project: Path, capsys):
    """'snodo ready --json' outputs valid JSON matching schema 'snodo.ready.v1'."""
    args = SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=True)
    exit_code = ready_command(args)

    assert exit_code == 0
    captured = capsys.readouterr()

    data = json.loads(captured.out)
    assert data["schema"] == "snodo.ready.v3"
    assert data["ok"] is True
    assert data["protocol_id"] == "proto-readiness"
    assert isinstance(data["score"], int)
    assert data["total_checks"] >= 2
    assert "findings" in data
    assert any(f["id"].startswith("architecture_decisions") for f in data["findings"])
    assert set(data["extensions"]) == {
        "snodo.providers", "snodo.validators", "snodo.validator_tools",
        "snodo.predicates", "snodo.coders", "snodo.trackers",
    }


def test_ready_reports_template_drift_and_json_finding(git_project: Path, capsys):
    from snodo.protocols import template_protocol

    protocol = template_protocol("solo")
    data = protocol.model_dump(mode="json")
    data["validators"] = [v for v in data["validators"] if v["validator_id"] != "acceptance"]
    (git_project / ".snodo" / "protocol.yml").write_text(yaml.safe_dump(data))

    result = ready_command(SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=True))
    output = json.loads(capsys.readouterr().out)
    finding = next(f for f in output["findings"] if f["id"] == "protocol_template_drift")
    assert result == 0
    assert finding["severity"] == "info"
    assert "validators: 1" in finding["finding"]
    assert "snodo protocol diff" in finding["remediation"]


def test_ready_omits_template_drift_for_matching_and_bespoke_protocols(git_project: Path, capsys):
    from snodo.protocols import template_protocol

    path = git_project / ".snodo" / "protocol.yml"
    for protocol in (
        template_protocol("solo"),
        template_protocol("solo").model_copy(update={"protocol_id": "bespoke", "metadata": {}}),
    ):
        path.write_text(yaml.safe_dump(protocol.model_dump(mode="json")))
        assert ready_command(SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=True)) == 0
        output = json.loads(capsys.readouterr().out)
        assert not any(f["id"] == "protocol_template_drift" for f in output["findings"])


def test_ready_json_stdout_is_identical_with_tty_stderr(git_project: Path, monkeypatch):
    """The interactive indicator never changes machine-readable stdout."""
    import io
    import sys
    from snodo.cli.spinner import wave_while_silent

    class TTY(io.StringIO):
        encoding = "utf-8"

        def isatty(self):
            return True

    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("SNODO_NO_SPINNER", raising=False)
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setattr("snodo.project.get_project_id", lambda _root: ("test-project", None))
    monkeypatch.setattr("snodo.project.scope_for_project_id", lambda _project_id: "local")
    # Warm project identity/plugin discovery so the compared runs exercise only
    # the stream mode and not first-use initialization.
    ready_command(SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=True))
    outputs = []
    stderr_outputs = []
    for stderr in (TTY(), io.StringIO()):
        stdout = io.StringIO()
        monkeypatch.setattr(sys, "stdout", stdout)
        monkeypatch.setattr(sys, "stderr", stderr)
        with wave_while_silent("checking readiness"):
            if stderr.isatty():
                time.sleep(0.35)
            assert ready_command(SimpleNamespace(
                mode=None, protocol=".snodo/protocol.yml", json=True,
            )) == 0
        outputs.append(stdout.getvalue().encode())
        stderr_outputs.append(stderr.getvalue())
    assert outputs[0] == outputs[1]
    assert json.loads(outputs[0])["ok"] is True
    assert "checking readiness" in stderr_outputs[0]


@pytest.fixture
def validator_registry():
    """Hand out the shared registry and put it back as it was, for the tests that follow."""
    from snodo.validators.registry import _default_registry

    snapshot = _default_registry.snapshot()
    yield _default_registry
    _default_registry.restore(snapshot)


@pytest.mark.parametrize("load_error, expected_status", [(None, "installed"), (ImportError("missing dependency"), "failed")])
def test_ready_reports_validator_extension_status(
    git_project: Path, capsys, monkeypatch, validator_registry, load_error, expected_status,
):
    from snodo.validators.context import ValidatorBase

    class FakeValidator(ValidatorBase):
        @classmethod
        def registered_type(cls):
            return "ready_fake"

        def evaluate(self, context):
            raise NotImplementedError

    class FakeEntryPoint:
        name = "ready_fake"

        def load(self):
            if load_error:
                raise load_error
            return FakeValidator

    monkeypatch.setattr("importlib.metadata.entry_points", lambda **kwargs: [FakeEntryPoint()])
    validator_registry.discover_plugins()

    code = ready_command(SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=True))
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    plugin = data["extensions"]["snodo.validators"]["ready_fake"]
    assert plugin["status"] == expected_status
    if load_error:
        assert "ImportError: missing dependency" == plugin["error"]


def test_ready_reports_unknown_and_legacy_capability_grants(git_project: Path, capsys):
    proto_file = git_project / ".snodo" / "protocol.yml"
    protocol_data = yaml.safe_load(proto_file.read_text())
    protocol_data["modes"][0]["tools"] = ["plan", "not_a_real_capability", "plna"]
    proto_file.write_text(yaml.safe_dump(protocol_data))

    exit_code = ready_command(SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=True))
    assert exit_code == 0
    result = json.loads(capsys.readouterr().out)
    assert len(result["warnings"]) == 2
    assert any("Mode 'plan'" in warning and "'not_a_real_capability'" in warning for warning in result["warnings"])
    assert any("'plna'" in warning and "Known capabilities:" in warning for warning in result["warnings"])


def test_mcp_ready_reports_same_capability_warning(git_project: Path, monkeypatch):
    from snodo.mcp.diagnostic_handlers import DiagnosticToolHandler

    proto_file = git_project / ".snodo" / "protocol.yml"
    protocol_data = yaml.safe_load(proto_file.read_text())
    protocol_data["modes"][0]["tools"] = ["not_a_real_capability"]
    proto_file.write_text(yaml.safe_dump(protocol_data))
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: str(git_project))

    result = DiagnosticToolHandler(str(git_project)).ready({})
    assert result["ok"] is True
    assert len(result["warnings"]) == 1
    assert "Mode 'plan'" in result["warnings"][0]
    assert "unknown capability 'not_a_real_capability'" in result["warnings"][0]


def test_mcp_ready_uses_the_served_project_not_the_process_cwd(git_project: Path, tmp_path, monkeypatch):
    """Claude Desktop starts MCP servers outside the project; ready must still find it."""
    from snodo.mcp.diagnostic_handlers import DiagnosticToolHandler

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.delenv("SNODO_PROJECT_ROOT", raising=False)

    result = DiagnosticToolHandler(str(git_project)).ready({})

    assert result["ok"] is True, result
    assert Path(result["project_root"]).resolve() == git_project.resolve()


def test_ready_cmd_audit_event_emission(git_project: Path, capsys, monkeypatch):
    """Running 'snodo ready' logs a 'readiness_checked' audit event with repository findings only and workstation count."""
    # Ensure there is a workstation finding by setting a model requiring an unset env var
    proto_file = git_project / ".snodo" / "protocol.yml"
    protocol_data = yaml.safe_load(proto_file.read_text())
    protocol_data["validators"][0]["model"] = "claude-3-5-sonnet-20241022"
    proto_file.write_text(yaml.safe_dump(protocol_data))
    subprocess.run(["git", "add", ".snodo/protocol.yml"], cwd=git_project, check=True)
    subprocess.run(["git", "commit", "-qm", "update protocol model"], cwd=git_project, check=True)

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    audit_log_path = git_project / ".snodo" / "audit.log"
    audit_log = AuditLog(str(audit_log_path))
    monkeypatch.setattr("snodo.infrastructure.audit.get_audit_log", lambda project_id=None: audit_log)

    args = SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=False)
    exit_code = ready_command(args)
    assert exit_code == 0

    # 1. Terminal report still shows workstation finding
    captured = capsys.readouterr().out
    assert "Workstation Readiness" in captured
    assert "ANTHROPIC_API_KEY" in captured

    # 2. Audit event contains only repository findings and workstation_findings_count
    events = audit_log.get_history()
    assert len(events) >= 1
    readiness_events = [e for e in events if e.event_type == "readiness_checked"]
    assert len(readiness_events) == 1

    event_data = readiness_events[0].data
    assert event_data["protocol_id"] == "proto-readiness"
    assert "score" in event_data
    assert "findings" in event_data
    assert "workstation_findings_count" in event_data
    assert event_data["workstation_findings_count"] >= 1
    assert event_data["repository_findings_count"] == len(event_data["findings"])

    # No workstation findings in the transmitted event
    for f in event_data["findings"]:
        assert f["kind"] == "repository"
        assert "ANTHROPIC_API_KEY" not in str(f)
        assert str(git_project) not in f["finding"]
        assert str(git_project) not in f["remediation"]


def test_ready_cmd_not_in_project(monkeypatch, capsys):
    """ready_command returns error when not in a snodo project root."""
    monkeypatch.setattr("snodo.infrastructure.paths.resolve_project_root", lambda: None)
    args = SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=False)
    exit_code = ready_command(args)

    assert exit_code != 0
    captured = capsys.readouterr()
    assert "Not inside a snodo project" in captured.err


def test_ready_cmd_unknown_mode(git_project: Path, capsys):
    """ready_command fails cleanly when an unknown mode is provided."""
    args = SimpleNamespace(mode="nonexistent_mode", protocol=".snodo/protocol.yml", json=False)
    exit_code = ready_command(args)

    assert exit_code != 0
    captured = capsys.readouterr()
    assert "Unknown mode 'nonexistent_mode'" in captured.err


def test_ready_reports_mcp_install_dependency_drift(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from snodo.cli.commands.ready_cmd import _append_mcp_install_findings
    from snodo.mcp.installer import ClientTarget

    launcher = tmp_path / "python"
    launcher.touch()
    launcher.chmod(0o755)
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {
        "snodo-demo-build": {"command": str(launcher), "args": ["-m", "snodo", "serve"]},
    }}))
    target = ClientTarget("Claude Desktop", config, "mcpServers", "json")
    monkeypatch.setattr("snodo.mcp.installer.known_client_targets", lambda: [target])
    monkeypatch.setattr("snodo.cli.commands.ready_cmd.subprocess.run", lambda *a, **k: SimpleNamespace(returncode=1))
    assessment = SimpleNamespace(workstation_findings=[])

    _append_mcp_install_findings(assessment)

    assert len(assessment.workstation_findings) == 1
    finding = assessment.workstation_findings[0]
    assert "dependencies" in finding.description
    assert "Claude Desktop" in finding.description
    assert str(config) in finding.description
    assert "snodo serve --mcp-install" in finding.remediation


def test_ready_skips_remote_mcp_entries_and_distinguishes_clients(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from snodo.cli.commands.ready_cmd import _append_mcp_install_findings
    from snodo.mcp.installer import ClientTarget

    local = tmp_path / "python"
    local.touch()
    configs = [
        ClientTarget("Claude Desktop", tmp_path / "claude.json", "mcpServers", "json"),
        ClientTarget("Codex", tmp_path / "codex.json", "mcp_servers", "json"),
    ]
    configs[0].config_path.write_text(json.dumps({"mcpServers": {
        "snodo-remote": {"command": "ssh", "args": ["host", "snodo"]},
        "snodo-local": {"command": str(local), "args": ["-m", "snodo"]},
    }}))
    configs[1].config_path.write_text(json.dumps({"mcp_servers": {
        "snodo-local": {"command": str(local), "args": ["-m", "snodo"]},
    }}))
    monkeypatch.setattr("snodo.mcp.installer.known_client_targets", lambda: configs)
    monkeypatch.setattr("snodo.cli.commands.ready_cmd.subprocess.run", lambda *a, **k: SimpleNamespace(returncode=1))
    assessment = SimpleNamespace(workstation_findings=[])

    _append_mcp_install_findings(assessment)

    assert len(assessment.workstation_findings) == 2
    descriptions = [f.description for f in assessment.workstation_findings]
    assert all("snodo-local" in d for d in descriptions)
    assert all("snodo-remote" not in d for d in descriptions)
    assert "Claude Desktop" in descriptions[0] and "claude.json" in descriptions[0]
    assert "Codex" in descriptions[1] and "codex.json" in descriptions[1]


def test_ready_mcp_probe_runs_once_for_ten_entries_sharing_a_launcher(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from snodo.cli.commands.ready_cmd import _append_mcp_install_findings
    from snodo.mcp.installer import ClientTarget

    launcher = tmp_path / "python"
    launcher.touch()
    launcher.chmod(0o755)
    servers = {
        f"snodo-entry-{i}": {"command": str(launcher), "args": ["-m", "snodo", "serve"]}
        for i in range(10)
    }
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": servers}))
    target = ClientTarget("Claude Desktop", config, "mcpServers", "json")
    monkeypatch.setattr("snodo.mcp.installer.known_client_targets", lambda: [target])
    calls = []

    def fake_run(command, *args, **kwargs):
        calls.append(tuple(command))
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr("snodo.cli.commands.ready_cmd.subprocess.run", fake_run)
    assessment = SimpleNamespace(workstation_findings=[])

    _append_mcp_install_findings(assessment)

    assert calls == [(str(launcher), "-c", "import snodo.cli.main; import snodo.mcp.server")]
    assert len(assessment.workstation_findings) == 10
    assert {f.id for f in assessment.workstation_findings} == {
        f"mcp_install_snodo-entry-{i}" for i in range(10)
    }
    assert all("cannot import Snodo CLI/MCP dependencies" in f.description
               for f in assessment.workstation_findings)


def test_ready_mcp_probe_runs_once_per_distinct_command(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from snodo.cli.commands.ready_cmd import _append_mcp_install_findings
    from snodo.mcp.installer import ClientTarget

    first = tmp_path / "python-a"
    second = tmp_path / "python-b"
    for launcher in (first, second):
        launcher.touch()
        launcher.chmod(0o755)
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {
        "snodo-a-1": {"command": str(first), "args": ["-m", "snodo"]},
        "snodo-a-2": {"command": str(first), "args": ["-m", "snodo"]},
        "snodo-b-1": {"command": str(second), "args": ["-m", "snodo"]},
        "snodo-b-2": {"command": str(second), "args": ["-m", "snodo"]},
    }}))
    target = ClientTarget("Claude Desktop", config, "mcpServers", "json")
    monkeypatch.setattr("snodo.mcp.installer.known_client_targets", lambda: [target])
    calls = []

    def fake_run(command, *args, **kwargs):
        calls.append(command[0])
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr("snodo.cli.commands.ready_cmd.subprocess.run", fake_run)
    assessment = SimpleNamespace(workstation_findings=[])

    _append_mcp_install_findings(assessment)

    assert sorted(calls) == sorted([str(first), str(second)])
    assert len(assessment.workstation_findings) == 4


def test_ready_mcp_probe_distinguishes_launcher_arguments(tmp_path, monkeypatch):
    from collections import Counter
    from types import SimpleNamespace
    from snodo.cli.commands.ready_cmd import _append_mcp_install_findings
    from snodo.mcp.installer import ClientTarget

    launcher = tmp_path / "python"
    launcher.touch()
    launcher.chmod(0o755)
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {
        "snodo-serve": {"command": str(launcher), "args": ["-m", "snodo", "serve"]},
        "snodo-stdio": {"command": str(launcher), "args": ["-m", "snodo"]},
    }}))
    target = ClientTarget("Claude Desktop", config, "mcpServers", "json")
    monkeypatch.setattr("snodo.mcp.installer.known_client_targets", lambda: [target])
    calls = []

    def fake_run(command, *args, **kwargs):
        calls.append(command[0])
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr("snodo.cli.commands.ready_cmd.subprocess.run", fake_run)
    assessment = SimpleNamespace(workstation_findings=[])

    _append_mcp_install_findings(assessment)

    assert Counter(calls) == Counter({str(launcher): 2})
    assert len(assessment.workstation_findings) == 2


@pytest.mark.parametrize("failure", ["timeout", "oserror"])
def test_ready_mcp_probe_failure_marks_only_entries_using_that_launcher(tmp_path, monkeypatch, failure):
    from collections import Counter
    from types import SimpleNamespace
    from snodo.cli.commands.ready_cmd import _append_mcp_install_findings
    from snodo.mcp.installer import ClientTarget

    good = tmp_path / "python-good"
    bad = tmp_path / "python-bad"
    for launcher in (good, bad):
        launcher.touch()
        launcher.chmod(0o755)
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {
        "snodo-good-1": {"command": str(good), "args": ["-m", "snodo"]},
        "snodo-good-2": {"command": str(good), "args": ["-m", "snodo"]},
        "snodo-bad-1": {"command": str(bad), "args": ["-m", "snodo"]},
        "snodo-bad-2": {"command": str(bad), "args": ["-m", "snodo"]},
    }}))
    target = ClientTarget("Claude Desktop", config, "mcpServers", "json")
    monkeypatch.setattr("snodo.mcp.installer.known_client_targets", lambda: [target])
    calls = []

    def fake_run(command, *args, **kwargs):
        calls.append(command[0])
        if command[0] == str(bad):
            if failure == "timeout":
                raise subprocess.TimeoutExpired(command, 5)
            raise OSError("cannot execute")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("snodo.cli.commands.ready_cmd.subprocess.run", fake_run)
    assessment = SimpleNamespace(workstation_findings=[])

    _append_mcp_install_findings(assessment)

    assert Counter(calls) == Counter({str(good): 1, str(bad): 1})
    assert [f.id for f in assessment.workstation_findings] == [
        "mcp_install_snodo-bad-1", "mcp_install_snodo-bad-2",
    ]
    expected = (
        "took too long to start (this can be a slow computer)"
        if failure == "timeout"
        else "cannot execute or import Snodo CLI/MCP dependencies"
    )
    assert all(expected in f.description for f in assessment.workstation_findings)


def test_ready_mcp_probe_non_executable_absolute_launcher_needs_no_subprocess(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from snodo.cli.commands.ready_cmd import _append_mcp_install_findings
    from snodo.mcp.installer import ClientTarget

    missing = tmp_path / "snodo"
    existing = tmp_path / "python"
    existing.touch()
    existing.chmod(0o644)
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {
        "snodo-missing": {"command": str(missing), "args": []},
        "snodo-not-executable": {"command": str(existing), "args": ["-m", "snodo"]},
    }}))
    target = ClientTarget("Claude Desktop", config, "mcpServers", "json")
    monkeypatch.setattr("snodo.mcp.installer.known_client_targets", lambda: [target])

    def fail_run(*args, **kwargs):
        raise AssertionError("subprocess.run must not be called for a non-executable launcher")

    monkeypatch.setattr("snodo.cli.commands.ready_cmd.subprocess.run", fail_run)
    assessment = SimpleNamespace(workstation_findings=[])

    _append_mcp_install_findings(assessment)

    assert [f.id for f in assessment.workstation_findings] == [
        "mcp_install_snodo-missing", "mcp_install_snodo-not-executable",
    ]
    assert all("local Snodo launcher is not an executable absolute path" in f.description
               for f in assessment.workstation_findings)


def test_ready_mcp_findings_match_per_entry_reference_for_mixed_entries(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from snodo.cli.commands.ready_cmd import _append_mcp_install_findings
    from snodo.mcp.installer import ClientTarget

    good = tmp_path / "python-good"
    bad = tmp_path / "python-bad"
    oserr = tmp_path / "python-oserror"
    for launcher in (good, bad, oserr):
        launcher.touch()
        launcher.chmod(0o755)
    missing = tmp_path / "snodo"
    configs = [
        ClientTarget("Claude Desktop", tmp_path / "claude.json", "mcpServers", "json"),
        ClientTarget("Codex", tmp_path / "codex.json", "mcp_servers", "json"),
    ]
    configs[0].config_path.write_text(json.dumps({"mcpServers": {
        "snodo-ok-1": {"command": str(good), "args": ["-m", "snodo"]},
        "snodo-fail-1": {"command": str(bad), "args": ["-m", "snodo", "serve"]},
        "snodo-fail-2": {"command": str(bad), "args": ["-m", "snodo", "serve"]},
        "snodo-oserror": {"command": str(oserr), "args": ["-m", "snodo"]},
        "snodo-missing": {"command": str(missing), "args": []},
        "snodo-remote": {"command": "ssh", "args": ["host", "snodo"]},
        "other-tool": {"command": str(good), "args": ["-m", "snodo"]},
    }}))
    configs[1].config_path.write_text(json.dumps({"mcp_servers": {
        "snodo-ok-2": {"command": str(good), "args": ["-m", "snodo"]},
        "snodo-fail-3": {"command": str(bad), "args": ["-m", "snodo", "serve"]},
        "snodo-fail-args": {"command": str(bad), "args": ["-m", "snodo", "serve", "--stdio"]},
    }}))
    monkeypatch.setattr("snodo.mcp.installer.known_client_targets", lambda: configs)
    calls = []

    def fake_run(command, *args, **kwargs):
        calls.append(tuple(command))
        if command[0] == str(bad):
            return SimpleNamespace(returncode=1)
        if command[0] == str(oserr):
            raise OSError("cannot execute")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("snodo.cli.commands.ready_cmd.subprocess.run", fake_run)
    assessment = SimpleNamespace(workstation_findings=[])
    _append_mcp_install_findings(assessment)

    def per_entry_reference():
        expected = []
        for target in configs:
            config = json.loads(target.config_path.read_text())
            for name, entry in config.get(target.servers_key, {}).items():
                if not name.startswith("snodo-") or not isinstance(entry, dict):
                    continue
                command = entry.get("command", "")
                args = entry.get("args", [])
                local_snodo = (
                    isinstance(command, str)
                    and Path(command).is_absolute()
                    and (Path(command).name in {"snodo", "snodo.exe"}
                         or (isinstance(args, list) and len(args) >= 2
                             and args[0] == "-m" and args[1] == "snodo"))
                )
                if not local_snodo:
                    continue
                launchable = bool(Path(command).is_file() and os.access(command, os.X_OK))
                reason = None
                if launchable:
                    try:
                        result = fake_run([command, "-c", "import snodo.cli.main; import snodo.mcp.server"])
                        if result.returncode != 0:
                            reason = "cannot import Snodo CLI/MCP dependencies"
                    except (OSError, subprocess.TimeoutExpired):
                        reason = "cannot execute or import Snodo CLI/MCP dependencies"
                else:
                    reason = "local Snodo launcher is not an executable absolute path"
                if reason:
                    from snodo.readiness.models import FindingSeverity, ReadinessFinding, ReadinessKind
                    expected.append(ReadinessFinding(
                        id=f"mcp_install_{name}", kind=ReadinessKind.WORKSTATION,
                        severity=FindingSeverity.WARN, modes=["all"],
                        description=(f"Installed MCP entry '{name}' for {target.name} "
                                     f"in {target.config_path} {reason}."),
                        remediation="Reinstall with 'snodo serve --mcp-install' to point at the current installation and refresh its dependencies.",
                        fix_cost=3,
                    ).to_dict())
        return expected

    assert len(calls) == 4
    assert [f.to_dict() for f in assessment.workstation_findings] == per_entry_reference()
