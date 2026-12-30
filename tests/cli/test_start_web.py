"""Behavior tests for ``snodo start --web`` opening the getting-started page."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from typer.testing import CliRunner

from snodo.cli.commands import start_cmd, start_handover
from snodo.start.memory import StartMemory, load_start, save_start


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def plain(text: str) -> str:
    """Compare output without colour codes, whether or not colours are on."""
    return ANSI_RE.sub("", text)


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
    for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(work)
    return SimpleNamespace(snodo_home=snodo_home, user_home=user_home, work=work)


def make_project(env, name: str) -> Path:
    project = env.work / name
    (project / ".snodo").mkdir(parents=True)
    (project / ".snodo" / "protocol.yml").write_text("protocol_id: solo\n", encoding="utf-8")
    return project


def serve_stand_in(monkeypatch, address: str = "http://127.0.0.1:55444"):
    calls: list[dict] = []

    def serve(projects, **kwargs):
        calls.append({"projects": list(projects), **kwargs})
        kwargs["on_ready"](address)

    monkeypatch.setattr(start_handover, "serve", serve)
    return calls


def test_without_a_project_serves_none_and_prints_the_page_address(env, monkeypatch, capsys):
    calls = serve_stand_in(monkeypatch)

    assert start_cmd.start_command(web=True) == 0

    assert len(calls) == 1
    assert calls[0]["projects"] == []
    assert calls[0]["page"] == "#/start"
    out = plain(capsys.readouterr().out)
    assert "http://127.0.0.1:55444/#/start" in out


def test_with_a_remembered_project_serves_that_project(env, monkeypatch, capsys):
    project = make_project(env, "dotgap")
    save_start(StartMemory(project=str(project.resolve())))
    calls = serve_stand_in(monkeypatch)

    assert start_cmd.start_command(web=True) == 0

    assert len(calls) == 1
    assert [item.path for item in calls[0]["projects"]] == [project.resolve()]
    assert calls[0]["page"] == "#/start"
    out = plain(capsys.readouterr().out)
    assert "http://127.0.0.1:55444/#/start" in out


def test_a_remembered_project_that_is_gone_opens_without_it(env, monkeypatch, capsys):
    save_start(StartMemory(project=str(env.work / "gone")))
    calls = serve_stand_in(monkeypatch)

    assert start_cmd.start_command(web=True) == 0

    assert len(calls) == 1
    assert calls[0]["projects"] == []
    assert calls[0]["page"] == "#/start"
    out = plain(capsys.readouterr().out)
    assert "http://127.0.0.1:55444/#/start" in out


def test_again_forgets_the_project_first(env, monkeypatch, capsys):
    project = make_project(env, "dotgap")
    save_start(
        StartMemory(
            project=str(project.resolve()),
            starter="dotgap",
            models_checked_at=123.0,
            models_fingerprint="abc123",
            cloud_offer_declined=True,
        )
    )
    calls = serve_stand_in(monkeypatch)

    assert start_cmd.start_command(web=True, again=True) == 0

    assert len(calls) == 1
    assert calls[0]["projects"] == []
    after = load_start()
    assert after.project is None
    assert after.starter is None
    assert after.models_checked_at == 123.0
    assert after.models_fingerprint == "abc123"
    assert after.cloud_offer_declined is True
    capsys.readouterr()


def test_web_with_json_is_refused_with_a_plain_sentence(env, monkeypatch, capsys):
    project = make_project(env, "dotgap")
    save_start(StartMemory(project=str(project.resolve())))
    calls = serve_stand_in(monkeypatch)

    assert start_cmd.start_command(web=True, json_output=True) == 1

    assert calls == []
    out = plain(capsys.readouterr().out)
    assert "--web cannot be used with --json." in out
    assert load_start().project == str(project.resolve())


def test_ssh_session_prints_the_tunnel_command(env, monkeypatch, capsys):
    calls = serve_stand_in(monkeypatch)
    monkeypatch.setenv("SSH_CONNECTION", "198.51.100.1 12345 203.0.113.9 22")
    monkeypatch.setattr("snodo.web.app.getpass.getuser", lambda: "alice")

    assert start_cmd.start_command(web=True) == 0

    out = plain(capsys.readouterr().out)
    assert "http://127.0.0.1:55444/#/start" in out
    from snodo.web import app as dashboard_app

    assert dashboard_app.SSH_NOTICE in out
    assert "ssh -N -L 55444:127.0.0.1:55444 alice@203.0.113.9" in out
    assert getattr(calls[0]["on_ready"], "handles_remote_hint", False) is True


def test_help_names_what_web_does():
    app = typer.Typer()
    start_cmd.register(app)

    result = CliRunner().invoke(app, ["--help"])

    assert result.exit_code == 0
    out = plain(result.output)
    assert "--web" in out
    assert "getting-started page" in out


def test_web_and_json_are_refused_from_the_command_line(env, monkeypatch, capsys):
    calls = serve_stand_in(monkeypatch)
    app = typer.Typer()
    start_cmd.register(app)

    result = CliRunner().invoke(app, ["--web", "--json"])

    assert result.exit_code == 1
    assert calls == []
    assert "--web cannot be used with --json." in plain(result.output)
