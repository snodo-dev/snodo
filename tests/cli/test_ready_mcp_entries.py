"""Tests for MCP entry findings in snodo ready.

FILE: tests/cli/test_ready_mcp_entries.py
"""

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

from snodo.cli.commands.ready_cmd import _append_mcp_install_findings
from snodo.mcp.installer import ClientTarget


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def _entry(command: Path, project: Path, mode: str = "build") -> dict:
    protocol = project / ".snodo" / "protocol.yml"
    prefix = [] if command.name.startswith("snodo") else ["-m", "snodo"]
    return {
        "command": str(command),
        "args": [*prefix, "serve", "--protocol", str(protocol), "--mode", mode],
    }


def _run(monkeypatch, configs, project_root, behave):
    target = ClientTarget("Claude Desktop", configs, "mcpServers", "json")
    monkeypatch.setattr("snodo.mcp.installer.known_client_targets", lambda: [target])
    calls = []

    def fake_run(command, *args, **kwargs):
        calls.append(tuple(command))
        return behave(command)

    monkeypatch.setattr("snodo.cli.commands.ready_cmd.subprocess.run", fake_run)
    assessment = SimpleNamespace(workstation_findings=[])
    _append_mcp_install_findings(assessment, project_root=project_root)
    return assessment.workstation_findings, calls


def test_working_python_and_snodo_entries_have_no_warning(tmp_path, monkeypatch):
    project = tmp_path / "project"
    python = _executable(tmp_path / "bin" / "python")
    snodo = _executable(tmp_path / "bin" / "snodo")
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {
        "snodo-project-python": _entry(python, project),
        "snodo-project-snodo": _entry(snodo, project),
    }}))

    def behave(command):
        assert command[0] in {str(python), str(snodo)}
        if command[0] == str(snodo):
            assert command[1:] == ["--version"]
        else:
            assert command[1:] == [
                "-c", "import snodo.cli.main; import snodo.mcp.server",
            ]
        return SimpleNamespace(returncode=0)

    findings, calls = _run(monkeypatch, config, project, behave)

    assert findings == []
    assert len(calls) == 2


def test_broken_python_and_snodo_entries_warn_by_name(tmp_path, monkeypatch):
    project = tmp_path / "project"
    python = _executable(tmp_path / "bin" / "python")
    snodo = _executable(tmp_path / "bin" / "snodo")
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {
        "snodo-project-python": _entry(python, project),
        "snodo-project-snodo": _entry(snodo, project),
    }}))

    findings, _ = _run(
        monkeypatch, config, project, lambda command: SimpleNamespace(returncode=1),
    )

    assert [f.id for f in findings] == [
        "mcp_install_snodo-project-python",
        "mcp_install_snodo-project-snodo",
    ]
    assert all("cannot import Snodo CLI/MCP dependencies" in f.description
               for f in findings)


def test_three_broken_entries_of_other_projects_share_one_line(tmp_path, monkeypatch):
    project = tmp_path / "project"
    python = _executable(tmp_path / "bin" / "python")
    snodo = _executable(tmp_path / "bin" / "snodo")
    servers = {
        f"snodo-other-{i}-{mode}": _entry(
            python if i % 2 else snodo, tmp_path / f"other-{i}", mode,
        )
        for i, mode in enumerate(("build", "review"))
    }
    servers.update({
        "snodo-other-third-plan": _entry(
            snodo, tmp_path / "other-third", "plan",
        ),
    })
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": servers}))

    findings, calls = _run(
        monkeypatch, config, project, lambda command: SimpleNamespace(returncode=1),
    )

    assert len(calls) == len({(entry["command"], tuple(entry["args"]))
                             for entry in servers.values()})
    other = [f for f in findings if f.id == "mcp_install_other_projects"]
    assert len(findings) == 1
    assert len(other) == 1
    assert "3" in other[0].description
    assert "other projects" in other[0].description
    assert all(name not in other[0].description for name in servers)


def test_timed_out_probe_mentions_slowness_not_missing_dependencies(tmp_path, monkeypatch):
    project = tmp_path / "project"
    python = _executable(tmp_path / "bin" / "python")
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {
        "snodo-project-build": _entry(python, project),
    }}))

    def behave(command):
        raise subprocess.TimeoutExpired(command, 5)

    findings, _ = _run(monkeypatch, config, project, behave)

    assert len(findings) == 1
    description = findings[0].description
    assert "took too long" in description
    assert "slow computer" in description
    assert "missing" not in description


def test_single_broken_entry_of_other_project_uses_singular_line(tmp_path, monkeypatch):
    project = tmp_path / "project"
    python = _executable(tmp_path / "bin" / "python")
    config = tmp_path / "claude.json"
    config.write_text(json.dumps({"mcpServers": {
        "snodo-other-build": _entry(python, tmp_path / "other"),
    }}))

    findings, _ = _run(
        monkeypatch, config, project, lambda command: SimpleNamespace(returncode=1),
    )

    assert len(findings) == 1
    assert findings[0].id == "mcp_install_other_projects"
    description = findings[0].description
    assert "1 installed MCP entry" in description
    assert "does not work" in description
    assert "entries" not in description
    assert "do not work" not in description
