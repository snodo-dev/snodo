"""Tests for the getting-started agent step's plain-data functions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from snodo.infrastructure.audit import AuditLog
from snodo.mcp import installer
from snodo.start.agent_step import (
    AgentText,
    agent_text,
    connect_agents,
    find_agents,
    second_agent_text,
    start_command,
)
from snodo.start.memory import StartMemory, save_start
from snodo.start.starters import get_starter, read_starter_protocol


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Give each test its own home folders and no inherited agent overrides."""
    snodo_home = tmp_path / "snodo-home"
    monkeypatch.setenv("SNODO_HOME", str(snodo_home))
    user_home = tmp_path / "user-home"
    user_home.mkdir()
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user_home / ".config"))
    for variable in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "COPILOT_HOME"):
        monkeypatch.delenv(variable, raising=False)
    return user_home, snodo_home


def make_project(root: Path, name: str = "project") -> Path:
    project = root / name
    snodo_dir = project / ".snodo"
    snodo_dir.mkdir(parents=True, exist_ok=True)
    (snodo_dir / "protocol.yml").write_text(
        read_starter_protocol(), encoding="utf-8"
    )
    return project


def add_claude_code_entry(user_home: Path, project: Path) -> Path:
    config_path = user_home / ".claude.json"
    config_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "snodo-project-producer": {
                        "command": "old-snodo",
                        "args": [
                            "serve",
                            "--protocol",
                            str(project / ".snodo" / "protocol.yml"),
                            "--mode",
                            "producer",
                        ],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    return config_path


def test_no_agent_is_found_and_nothing_is_created(env, tmp_path, capsys):
    user_home, _snodo_home = env
    project = make_project(tmp_path)

    agents = find_agents(project)
    assert agents == []

    result = connect_agents(project, ["Claude Code"])
    assert result.agents == ()
    assert result.restart == ()
    assert not (user_home / ".claude.json").exists()
    assert not (user_home / ".claude").exists()
    assert capsys.readouterr().out == ""


def test_two_agents_one_connected_before_and_other_entries_stay_unchanged(
    env, tmp_path, capsys
):
    user_home, snodo_home = env
    project = make_project(tmp_path)
    claude_config = add_claude_code_entry(user_home, project)
    claude_data = json.loads(claude_config.read_text(encoding="utf-8"))
    claude_data["mcpServers"]["keep-this"] = {"command": "other-tool"}
    claude_config.write_text(json.dumps(claude_data), encoding="utf-8")

    cursor_config = installer.get_cursor_config_path()
    cursor_config.parent.mkdir(parents=True)
    cursor_data = {
        "theme": "dark",
        "mcpServers": {
            "unrelated": {"command": "keep-me", "args": ["--flag"]},
        },
    }
    cursor_config.write_text(json.dumps(cursor_data), encoding="utf-8")

    found = {agent.name: agent for agent in find_agents(project)}
    assert set(found) == {"Claude Code", "Cursor"}
    assert found["Claude Code"].has_entry is True
    assert found["Cursor"].has_entry is False
    assert found["Cursor"].config_path == cursor_config

    result = connect_agents(project, ["Claude Code", "Cursor"])
    by_name = {item.name: item for item in result.agents}
    assert set(by_name) == {"Claude Code", "Cursor"}
    assert by_name["Claude Code"].connected_before is True
    assert by_name["Claude Code"].connected is False
    assert by_name["Claude Code"].config_path == claude_config
    assert by_name["Cursor"].connected is True
    assert by_name["Cursor"].connected_before is False
    assert by_name["Cursor"].config_path == cursor_config
    assert set(result.restart) == {"Claude Code", "Cursor"}

    updated_cursor = json.loads(cursor_config.read_text(encoding="utf-8"))
    assert updated_cursor["theme"] == "dark"
    assert updated_cursor["mcpServers"]["unrelated"] == cursor_data["mcpServers"]["unrelated"]
    assert "snodo-project-producer" in updated_cursor["mcpServers"]

    updated_claude = json.loads(claude_config.read_text(encoding="utf-8"))
    assert updated_claude["mcpServers"]["keep-this"] == {"command": "other-tool"}
    assert "snodo-project-producer" in updated_claude["mcpServers"]

    events = AuditLog(str(snodo_home / "audit.log")).get_history("install_registered")
    assert len(events) == 1
    assert events[0].data["project_name"] == "project"
    assert str(cursor_config) in events[0].data["config_paths"]
    assert capsys.readouterr().out == ""


def test_broken_config_is_reported_and_stays_byte_for_byte_the_same(
    env, tmp_path
):
    user_home, _snodo_home = env
    project = make_project(tmp_path)
    config_path = user_home / ".claude.json"
    original = b'{ "mcpServers": {broken json}\n   \n'
    config_path.write_bytes(original)

    found = find_agents(project)
    assert len(found) == 1
    assert found[0].name == "Claude Code"
    assert found[0].has_entry is False
    assert found[0].config_path == config_path

    result = connect_agents(project, ["Claude Code"])
    assert len(result.agents) == 1
    connection = result.agents[0]
    assert connection.left_alone is True
    assert connection.connected is False
    assert connection.connected_before is False
    assert connection.config_path == config_path
    assert result.restart == ()
    assert config_path.read_bytes() == original


def test_texts_for_a_starter_project_and_an_own_project(env, tmp_path, capsys):
    user_home, snodo_home = env
    starter_project = make_project(tmp_path, "my-dotgap")
    save_start(
        StartMemory(project=str(starter_project.resolve()), starter="dotgap"),
        snodo_home,
    )
    dotgap = get_starter("dotgap")

    first = agent_text(starter_project, home=snodo_home)
    assert isinstance(first, AgentText)
    assert isinstance(first, str)
    assert "guide" in first.lower()
    assert "dispatch" in first.lower()
    assert str(dotgap.first_task) in first
    assert first.task == str(dotgap.first_task)
    assert first.against_decision is None

    second = second_agent_text(starter_project, home=snodo_home)
    assert isinstance(second, AgentText)
    assert str(dotgap.second_task) in second
    assert dotgap.second_task.against_decision in second
    assert second.against_decision == dotgap.second_task.against_decision
    assert second.against_decision == "docs/decisions/001-values-never-printed.md"
    assert str(second).count("001-values-never-printed.md") == 1
    assert "goes against" in second.lower()

    own_project = make_project(tmp_path, "my-own-project")
    save_start(StartMemory(project=str(own_project.resolve())), snodo_home)
    own = agent_text(own_project, home=snodo_home)
    assert isinstance(own, AgentText)
    assert "guide" in own.lower()
    assert "dispatch" in own.lower()
    assert "<what you want>" in own
    assert second_agent_text(own_project, home=snodo_home) is None
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    ("agent_name", "program"),
    [
        ("Claude Code", "claude"),
        ("Codex / ChatGPT desktop", "codex"),
        ("Gemini CLI", "gemini"),
    ],
)
def test_start_command_with_and_without_program_on_path(
    env, tmp_path, monkeypatch, agent_name, program
):
    user_home, _snodo_home = env
    project = make_project(tmp_path)
    (user_home / ".claude").mkdir()

    with_bin = tmp_path / "bin-with-program"
    with_bin.mkdir()
    executable = with_bin / program
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(with_bin))

    assert start_command(agent_name) == program
    found = {agent.name: agent for agent in find_agents(project)}
    assert found["Claude Code"].start_command == (
        "claude" if program == "claude" else None
    )

    empty_bin = tmp_path / "bin-empty"
    empty_bin.mkdir()
    monkeypatch.setenv("PATH", str(empty_bin))
    assert start_command(agent_name) is None
    found_without = {agent.name: agent for agent in find_agents(project)}
    assert found_without["Claude Code"].start_command is None


def test_a_broken_codex_config_is_left_alone_and_the_others_are_connected(env):
    user_home, _snodo_home = env
    project = make_project(user_home)
    codex = user_home / ".codex"
    codex.mkdir()
    broken = b"broken = ["
    (codex / "config.toml").write_bytes(broken)
    (user_home / ".cursor").mkdir()

    names = [agent.name for agent in find_agents(project)]
    result = connect_agents(project, names)

    by_name = {item.name: item for item in result.agents}
    assert by_name["Cursor"].connected is True
    left = next(item for item in result.agents if item.config_path == codex / "config.toml")
    assert left.left_alone is True
    assert left.name not in result.restart
    assert (codex / "config.toml").read_bytes() == broken
