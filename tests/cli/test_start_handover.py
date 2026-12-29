"""Behavior tests for the last two getting-started steps."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from snodo.cli.commands import start_cmd, start_handover
from snodo.start.agent_step import AgentConnection, ConnectResult
from snodo.start.memory import StartMemory, save_start
from snodo.start.steps import STEP_TITLES, Step
from snodo.start.starters import get_starter


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def plain(text: str) -> str:
    """Compare output without colour codes, whether or not colours are on."""
    return ANSI_RE.sub("", text)


class Screen:
    def __init__(self, inputs=()):
        self.lines: list[str] = []
        self.prompts: list[str] = []
        self.inputs = list(inputs)

    def print(self, text: str = "") -> None:
        self.lines.append(str(text))

    def print_raw(self, text: str = "") -> None:
        self.lines.append(str(text))

    def prompt(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return self.inputs.pop(0) if self.inputs else ""

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@pytest.fixture
def env(tmp_path, monkeypatch):
    snodo_home = tmp_path / "snodo-home"
    user_home = tmp_path / "user-home"
    work = tmp_path / "work"
    user_home.mkdir()
    work.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(snodo_home))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user_home / ".config"))
    monkeypatch.chdir(work)
    return SimpleNamespace(snodo_home=snodo_home, user_home=user_home, work=work)


def make_project(env, name: str, starter: str | None) -> Path:
    project = env.work / name
    (project / ".snodo").mkdir(parents=True)
    (project / ".snodo" / "protocol.yml").write_text("protocol_id: solo\n", encoding="utf-8")
    save_start(StartMemory(project=str(project.resolve()), starter=starter))
    return project


def fake_agent(name: str, *, has_entry: bool = False, command: str | None = None):
    return SimpleNamespace(
        name=name,
        has_entry=has_entry,
        config_path=Path("/tmp") / f"{name}.json",
        start_command=command,
    )


def test_found_agents_are_named_and_connected_after_enter(env, monkeypatch):
    project = make_project(env, "dotgap", "dotgap")
    starter = get_starter("dotgap")
    agents = [
        fake_agent("Claude Code", command="claude"),
        fake_agent("Cursor"),
    ]
    connected: list[tuple] = []

    def connect(project_path, names):
        connected.append((str(project_path), list(names)))
        return ConnectResult(
            agents=(
                AgentConnection(
                    "Claude Code",
                    env.user_home / ".claude.json",
                    connected=True,
                    start_command="claude",
                ),
                AgentConnection(
                    "Cursor",
                    env.user_home / ".cursor" / "mcp.json",
                    connected=True,
                ),
            ),
            restart=("Claude Code", "Cursor"),
        )

    monkeypatch.setattr(start_handover, "find_agents", lambda path: agents)
    monkeypatch.setattr(start_handover, "connect_agents", connect)
    monkeypatch.setattr(start_handover, "known_agent_names", lambda: ["Claude Code", "Cursor"])
    screen = Screen(inputs=[""])

    start_handover.handle_your_agent(screen)

    assert screen.prompts == ["Connect these agents? [Y/n]: "]
    assert connected == [(str(project), ["Claude Code", "Cursor"])]
    text = screen.text
    assert "Claude Code" in text and "Cursor" in text
    assert "connected" in text
    assert "Start again: Claude Code, Cursor" in text
    assert f"cd {project}" in text and "claude" in text
    assert str(starter.first_task) in " ".join(text.split())
    assert start_handover.SECOND_TASK_SENTENCE in text
    assert str(starter.second_task) in " ".join(text.split())


def test_no_to_connecting_changes_nothing_and_names_install(env, monkeypatch):
    make_project(env, "dotgap", "dotgap")
    agents = [fake_agent("Claude Code", command="claude")]
    calls: list = []

    monkeypatch.setattr(start_handover, "find_agents", lambda path: agents)
    monkeypatch.setattr(
        start_handover,
        "connect_agents",
        lambda project, names: calls.append((project, names)),
    )
    screen = Screen(inputs=["n"])

    start_handover.handle_your_agent(screen)

    assert calls == []
    assert "snodo install" in screen.text
    assert "Say this to your agent:" in screen.text


def test_no_agent_found_names_connectable_agents_and_install(env, monkeypatch):
    make_project(env, "dotgap", "dotgap")
    monkeypatch.setattr(start_handover, "find_agents", lambda path: [])
    monkeypatch.setattr(
        start_handover,
        "known_agent_names",
        lambda: ["Claude Code", "Cursor", "Gemini CLI"],
    )
    screen = Screen()

    start_handover.handle_your_agent(screen)

    assert screen.prompts == []
    assert "No agent was found on this computer." in screen.text
    assert "Claude Code" in screen.text and "Cursor" in screen.text
    assert "`snodo install` connects one later." in screen.text
    assert "Say this to your agent:" in screen.text


def test_starter_project_shows_both_texts_and_own_project_shows_one(env, monkeypatch):
    project = make_project(env, "dotgap", "dotgap")
    monkeypatch.setattr(start_handover, "find_agents", lambda path: [])
    monkeypatch.setattr(start_handover, "known_agent_names", lambda: [])
    starter = get_starter("dotgap")
    screen = Screen()

    start_handover.handle_your_agent(screen)

    assert str(starter.first_task) in " ".join(screen.text.split())
    assert start_handover.SECOND_TASK_SENTENCE in screen.text
    assert str(starter.second_task) in " ".join(screen.text.split())

    save_start(StartMemory(project=str(project.resolve()), starter=None))
    own_screen = Screen()
    start_handover.handle_your_agent(own_screen)

    assert "<what you want>" in own_screen.text
    assert start_handover.SECOND_TASK_SENTENCE not in own_screen.text


def test_watch_starts_dashboard_for_this_project_alone_with_both_addresses(
    env, monkeypatch
):
    project = make_project(env, "dotgap", "dotgap")
    calls: list[dict] = []

    def serve(projects, **kwargs):
        calls.append({"projects": list(projects), **kwargs})
        kwargs["on_ready"]("http://127.0.0.1:55444")

    monkeypatch.setattr(start_handover, "serve", serve)
    screen = Screen()

    start_handover.handle_watch(screen)

    assert len(calls) == 1
    assert [item.path for item in calls[0]["projects"]] == [project.resolve()]
    assert calls[0]["page"] == "#/now"
    assert "http://127.0.0.1:55444/#/now" in screen.text
    assert "the work, as it happens" in screen.text
    assert "http://127.0.0.1:55444/#/protocol" in screen.text
    assert "the house rules: each check, and what it does to a task" in screen.text
    assert "Ctrl-C" in screen.text
    assert f"snodo dashboard --web --projects {project}" in screen.text


def test_watch_in_ssh_shows_the_tunnel_instead_of_the_browser_prompt(
    env, monkeypatch
):
    make_project(env, "dotgap", "dotgap")

    def serve(projects, **kwargs):
        kwargs["on_ready"]("http://127.0.0.1:55444")

    monkeypatch.setattr(start_handover, "serve", serve)
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.9 22")
    monkeypatch.setattr("snodo.web.app.getpass.getuser", lambda: "alice")
    screen = Screen()

    start_handover.handle_watch(screen)

    from snodo.web import app as dashboard_app

    assert dashboard_app.SSH_NOTICE in screen.text
    assert (
        "ssh -N -L 55444:127.0.0.1:55444 alice@203.0.113.9" in screen.text
    )
    assert "Press Enter" not in screen.text


def test_watch_with_real_serve_shows_the_ssh_hint_once(
    env, monkeypatch, capsys
):
    import socket

    from snodo.web import app as dashboard_app

    make_project(env, "dotgap", "dotgap")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(socket.SOMAXCONN)
    port = sock.getsockname()[1]

    class Server:
        def __init__(self, config):
            self.config = config

        def run(self, sockets):
            self.sockets = list(sockets)

    monkeypatch.setattr(dashboard_app, "_bind_socket", lambda _port=None: sock)
    monkeypatch.setattr(dashboard_app.uvicorn, "Server", Server)
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.9 22")
    monkeypatch.setattr(dashboard_app.getpass, "getuser", lambda: "alice")
    try:
        screen = Screen()
        start_handover.handle_watch(screen)
        out = plain(capsys.readouterr().out)
        total = screen.text + "\n" + out
        assert total.count(dashboard_app.SSH_NOTICE) == 1
        assert f"ssh -N -L {port}:127.0.0.1:{port} alice@203.0.113.9" in total
        assert "Press Enter" not in total
    finally:
        sock.close()


def all_done_steps():
    facts = {
        "model_access": "Key found.",
        "models": "writes the code: a; checks the work: b",
        "project": "/tmp/project",
        "house_rules": "/tmp/project/.snodo/protocol.yml",
        "your_agent": "Claude Code has an entry for this project.",
        "watch": "The project has a job or a task.",
    }
    return [Step(step_id, title, True, facts[step_id]) for step_id, title in STEP_TITLES]


def test_second_start_shows_done_lines_text_and_dashboard_again(env, monkeypatch, capsys):
    project = make_project(env, "dotgap", "dotgap")
    starter = get_starter("dotgap")
    saved = [
        Step(
            "model_access",
            "Model access",
            True,
            "Key found.",
        ),
        Step(
            "models",
            "Models",
            True,
            "writes the code: a; checks the work: b",
        ),
        Step("project", "Project", True, str(project)),
        Step("house_rules", "House rules", True, str(project / ".snodo" / "protocol.yml")),
        Step("your_agent", "Your agent", True, "Claude Code has an entry for this project."),
        Step("watch", "Watch it work", True, "The project has a job or a task."),
    ]
    assert len(saved) == 6
    monkeypatch.setattr(start_cmd.steps_module, "read_steps", lambda home=None: saved)
    monkeypatch.setattr(start_cmd, "_is_interactive", lambda: True)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt="": (_ for _ in ()).throw(AssertionError(f"asked: {prompt}")),
    )
    calls: list = []

    def serve(projects, **kwargs):
        calls.append(list(projects))
        kwargs["on_ready"]("http://127.0.0.1:55333")

    monkeypatch.setattr(start_handover, "find_agents", lambda path: [fake_agent("Claude Code", has_entry=True)])
    monkeypatch.setattr(start_handover, "serve", serve)

    assert start_cmd.start_command() == 0
    first = plain(capsys.readouterr().out)
    assert "✓ Model access" in first
    assert "✓ Project" in first
    assert "✓ Your agent" in first
    assert "✓ Watch it work" in first
    assert str(starter.first_task) in " ".join(first.split())
    assert "the work, as it happens" in first

    assert start_cmd.start_command() == 0
    second = plain(capsys.readouterr().out)
    assert "✓ Your agent" in second
    assert "✓ Watch it work" in second
    assert str(starter.first_task) in " ".join(second.split())
    assert "http://127.0.0.1:55333/#/now" in second
    assert "http://127.0.0.1:55333/#/protocol" in second
    assert len(calls) == 2


def run_start_with_dashboard(monkeypatch, env, *, raise_interrupt: bool):
    project = make_project(env, "dotgap", "dotgap")
    steps = all_done_steps()
    monkeypatch.setattr(start_cmd.steps_module, "read_steps", lambda home=None: steps)
    monkeypatch.setattr(start_cmd, "_is_interactive", lambda: True)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setattr(
        "builtins.input",
        lambda prompt="": (_ for _ in ()).throw(AssertionError(f"asked: {prompt}")),
    )
    monkeypatch.setattr(start_handover, "find_agents", lambda path: [])

    def serve(projects, **kwargs):
        kwargs.get("on_ready", lambda _address: None)("http://127.0.0.1:55333")
        if raise_interrupt:
            raise KeyboardInterrupt

    monkeypatch.setattr(start_handover, "serve", serve)
    return project


@pytest.mark.parametrize("color_mode", ["force", "no_color"])
def test_start_output_works_with_colors_on_and_off(
    env, monkeypatch, capsys, color_mode
):
    if color_mode == "force":
        monkeypatch.delenv("NO_COLOR", raising=False)
        monkeypatch.setenv("FORCE_COLOR", "1")
    else:
        monkeypatch.delenv("FORCE_COLOR", raising=False)
        monkeypatch.setenv("NO_COLOR", "1")

    run_start_with_dashboard(monkeypatch, env, raise_interrupt=False)

    assert start_cmd.start_command() == 0
    raw = capsys.readouterr().out
    text = plain(raw)
    assert "✓ Your agent" in text
    assert "✓ Watch it work" in text
    assert "http://127.0.0.1:55333/#/now" in text
    if color_mode == "force":
        assert "\x1b[" in raw
    else:
        assert "\x1b[" not in raw


def test_ctrl_c_without_running_job_ends_without_stack_trace(env, monkeypatch, capsys):
    run_start_with_dashboard(monkeypatch, env, raise_interrupt=True)

    assert start_cmd.start_command() == 130
    out = plain(capsys.readouterr().out)
    assert "The dashboard stopped." in out
    assert "Traceback" not in out
    assert "go on" not in out


def test_ctrl_c_with_running_job_says_tasks_go_on(env, monkeypatch, capsys):
    project = run_start_with_dashboard(monkeypatch, env, raise_interrupt=True)
    job = project / ".snodo" / "jobs" / "j_running"
    job.mkdir(parents=True)
    (job / "state.json").write_text(json.dumps({"status": "running"}), encoding="utf-8")

    assert start_cmd.start_command() == 130
    out = plain(capsys.readouterr().out)
    assert "Your agent's tasks are still running; they go on." in out
    assert "Traceback" not in out


def test_json_asks_connects_and_starts_nothing(env, monkeypatch, capsys):
    make_project(env, "dotgap", "dotgap")
    called: list = []
    monkeypatch.setattr(start_handover, "connect_agents", lambda *a, **k: called.append("connect"))
    monkeypatch.setattr(start_handover, "serve", lambda *a, **k: called.append("serve"))

    assert start_cmd.start_command(json_output=True) == 0
    out = plain(capsys.readouterr().out)
    payload = json.loads(out)
    assert payload["schema"] == "snodo.start.v1"
    assert [row["id"] for row in payload["steps"]][-2:] == ["your_agent", "watch"]
    assert called == []


def test_missing_terminal_asks_connects_and_starts_nothing(env, monkeypatch, capsys):
    make_project(env, "dotgap", "dotgap")
    called: list = []
    monkeypatch.setattr(start_cmd, "_is_interactive", lambda: False)
    monkeypatch.setattr(start_handover, "connect_agents", lambda *a, **k: called.append("connect"))
    monkeypatch.setattr(start_handover, "serve", lambda *a, **k: called.append("serve"))

    assert start_cmd.start_command() == 1
    out = plain(capsys.readouterr().out)
    assert "! Your agent  step 5 of 6" in out
    assert "! Watch it work  step 6 of 6" in out
    assert called == []
