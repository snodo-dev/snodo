"""Tests for the getting-started agent and snodo cloud write routes."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.testclient import TestClient

from snodo.mcp import installer
from snodo.start.memory import StartMemory, load_start, save_start
from snodo.start.models_step import SignInResult
from snodo.start.starters import read_starter_protocol
from snodo.web import routes_start_agent
from snodo.web.start_work import StartWork

TOKEN = "page-token-123"
PLANTED_EMAIL = "planted.person@example.invalid"
PLANTED_TOKEN = "planted-token-value-987654"


def _client() -> tuple[TestClient, Starlette]:
    app = Starlette(routes=routes_start_agent.routes)
    app.state.page_token = TOKEN
    app.state.start_work = StartWork()
    return TestClient(app, base_url="http://localhost"), app


def _post(client: TestClient, path: str, body: dict) -> object:
    return client.post(path, json=body)


def _wait_done(work: StartWork, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = work.view()
        if view is not None and not view["running"]:
            return view
        time.sleep(0.01)
    raise AssertionError(f"Timed out after {timeout}s waiting for start work to finish: {work.view()!r}")


def _routes() -> list[str]:
    return [
        routes_start_agent.AGENTS_CONNECT_PATH,
        routes_start_agent.CLOUD_CONNECT_PATH,
        routes_start_agent.CLOUD_DECLINE_PATH,
    ]


def _bodies() -> dict[str, dict]:
    return {
        routes_start_agent.AGENTS_CONNECT_PATH: {"names": []},
        routes_start_agent.CLOUD_CONNECT_PATH: {},
        routes_start_agent.CLOUD_DECLINE_PATH: {},
    }


def _make_project(root: Path, name: str = "project") -> Path:
    project = root / name
    snodo_dir = project / ".snodo"
    snodo_dir.mkdir(parents=True, exist_ok=True)
    (snodo_dir / "protocol.yml").write_text(read_starter_protocol(), encoding="utf-8")
    return project


def _write_claude_config(home: Path, data: dict | None = None) -> Path:
    path = home / ".claude.json"
    path.write_text(
        json.dumps(data if data is not None else {"mcpServers": {}}),
        encoding="utf-8",
    )
    return path


def _write_cursor_config(home: Path, data: dict | None = None) -> Path:
    path = installer.get_cursor_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            data
            if data is not None
            else {
                "theme": "dark",
                "mcpServers": {"keep-me": {"command": "other-tool"}},
            }
        ),
        encoding="utf-8",
    )
    return path


def test_every_route_refuses_a_missing_and_a_wrong_page_token() -> None:
    client, app = _client()
    app.state.start_work = StartWork()
    called: list[str] = []
    original_connect = routes_start_agent.connect_agents
    original_sign_in = routes_start_agent.sign_in
    routes_start_agent.connect_agents = (
        lambda project, names: called.append("connect")
    )
    routes_start_agent.sign_in = lambda *a, **k: called.append("sign-in")
    try:
        for path, body in _bodies().items():
            missing = _post(client, path, body)
            assert missing.status_code == 403
            assert missing.json() == routes_start_agent.TOKEN_ERROR_BODY

            wrong = _post(client, path, {**body, "page_token": "wrong"})
            assert wrong.status_code == 403
            assert wrong.json() == routes_start_agent.TOKEN_ERROR_BODY

            not_string = _post(client, path, {**body, "page_token": 123})
            assert not_string.status_code == 403
    finally:
        routes_start_agent.connect_agents = original_connect
        routes_start_agent.sign_in = original_sign_in

    assert called == []
    assert app.state.start_work.view() is None


def test_bad_body_is_a_plain_error_with_a_status_from_400_to_499() -> None:
    client, _app = _client()
    for path in _routes():
        invalid = client.post(
            path,
            content=b"{broken",
            headers={"content-type": "application/json"},
        )
        assert 400 <= invalid.status_code < 500
        assert set(invalid.json()) == {"error"}
        assert "\n" not in invalid.json()["error"]

        listed = _post(client, path, ["not", "an", "object"])
        assert 400 <= listed.status_code < 500
        assert set(listed.json()) == {"error"}


def test_one_of_two_agents_is_connected_and_the_other_is_untouched(
    tmp_path, monkeypatch
) -> None:
    project = _make_project(tmp_path)
    user_home = tmp_path / "user-home"
    user_home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "snodo-home"))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user_home / ".config"))
    for variable in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "COPILOT_HOME"):
        monkeypatch.delenv(variable, raising=False)
    claude = _write_claude_config(
        user_home,
        {"mcpServers": {"keep-this": {"command": "other-tool"}}},
    )
    claude_before = claude.read_bytes()
    cursor = _write_cursor_config(user_home)
    save_start(StartMemory(project=str(project.resolve())), tmp_path / "snodo-home")

    client, _app = _client()
    response = _post(
        client,
        routes_start_agent.AGENTS_CONNECT_PATH,
        {"page_token": TOKEN, "names": ["Cursor"]},
    )

    assert response.status_code == 200
    assert response.json() == {
        "agents": [{"name": "Cursor", "status": "connected"}]
    }
    assert claude.read_bytes() == claude_before
    assert "snodo-project-" not in claude.read_text(encoding="utf-8")
    cursor_data = json.loads(cursor.read_text(encoding="utf-8"))
    assert cursor_data["theme"] == "dark"
    assert cursor_data["mcpServers"]["keep-me"] == {"command": "other-tool"}
    assert any(name.startswith("snodo-project-") for name in cursor_data["mcpServers"])

    again = _post(
        client,
        routes_start_agent.AGENTS_CONNECT_PATH,
        {"page_token": TOKEN, "names": ["Cursor"]},
    )
    assert again.status_code == 200
    assert again.json() == {
        "agents": [{"name": "Cursor", "status": "connected_before"}]
    }


def test_unreadable_agent_config_is_left_alone(tmp_path, monkeypatch) -> None:
    project = _make_project(tmp_path)
    user_home = tmp_path / "user-home"
    user_home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "snodo-home"))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user_home / ".config"))
    for variable in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "COPILOT_HOME"):
        monkeypatch.delenv(variable, raising=False)
    broken = b'{ "mcpServers": {broken json}\n   \n'
    claude = user_home / ".claude.json"
    claude.write_bytes(broken)
    save_start(StartMemory(project=str(project.resolve())), tmp_path / "snodo-home")

    client, _app = _client()
    response = _post(
        client,
        routes_start_agent.AGENTS_CONNECT_PATH,
        {"page_token": TOKEN, "names": ["Claude Code"]},
    )

    assert response.status_code == 200
    assert response.json() == {
        "agents": [{"name": "Claude Code", "status": "left_alone"}]
    }
    assert claude.read_bytes() == broken


def test_no_chosen_project_is_refused_and_connects_nothing(tmp_path, monkeypatch) -> None:
    user_home = tmp_path / "user-home"
    user_home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "snodo-home"))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user_home / ".config"))
    for variable in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "COPILOT_HOME"):
        monkeypatch.delenv(variable, raising=False)
    cursor = _write_cursor_config(user_home)
    before = cursor.read_bytes()
    called: list[tuple] = []
    monkeypatch.setattr(
        routes_start_agent,
        "connect_agents",
        lambda project, names: called.append((project, names)),
    )

    client, _app = _client()
    response = _post(
        client,
        routes_start_agent.AGENTS_CONNECT_PATH,
        {"page_token": TOKEN, "names": ["Cursor"]},
    )

    assert 400 <= response.status_code < 500
    assert set(response.json()) == {"error"}
    assert "project" in response.json()["error"].lower()
    assert "\n" not in response.json()["error"]
    assert called == []
    assert cursor.read_bytes() == before


def test_empty_names_connects_nothing_even_with_a_project(tmp_path, monkeypatch) -> None:
    project = _make_project(tmp_path)
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "snodo-home"))
    save_start(StartMemory(project=str(project.resolve())), tmp_path / "snodo-home")
    called: list[tuple] = []
    monkeypatch.setattr(
        routes_start_agent,
        "connect_agents",
        lambda project, names: called.append((project, names)),
    )

    client, _app = _client()
    response = _post(
        client,
        routes_start_agent.AGENTS_CONNECT_PATH,
        {"page_token": TOKEN, "names": []},
    )

    assert response.status_code == 200
    assert response.json() == {"agents": []}
    assert called == []


def test_invalid_names_field_is_refused() -> None:
    client, _app = _client()
    for names in (None, "Cursor", [1]):
        body = {"page_token": TOKEN}
        if names is not None:
            body["names"] = names
        response = _post(client, routes_start_agent.AGENTS_CONNECT_PATH, body)
        assert 400 <= response.status_code < 500
        assert set(response.json()) == {"error"}


def test_cloud_sign_in_runs_in_the_background_prints_in_terminal_and_finishes(
    monkeypatch, capsys
) -> None:
    monkeypatch.setattr(routes_start_agent, "can_open_browser", lambda: True)
    started = threading.Event()
    release = threading.Event()

    def fake_sign_in(on_line=None, **_kwargs):
        on_line("Open https://sign-in.example.test/start")
        on_line(f"Signed in as {PLANTED_EMAIL} token={PLANTED_TOKEN}")
        started.set()
        assert release.wait(30), "Timed out waiting for work to be released"
        on_line("Compare code ABCD-EFGH")
        return SignInResult(True, True, False, "Signed in to snodo cloud.")

    monkeypatch.setattr(routes_start_agent, "sign_in", fake_sign_in)
    client, app = _client()

    response = _post(
        client,
        routes_start_agent.CLOUD_CONNECT_PATH,
        {"page_token": TOKEN},
    )

    assert response.status_code == 202
    assert started.wait(30), "Timed out waiting for work to start"
    running = app.state.start_work.view()
    assert running["name"] == "cloud"
    assert running["running"] is True
    lines = " ".join(running["lines"]).lower()
    assert "waiting" in lines
    assert "terminal" in lines
    assert "https://" not in lines
    assert PLANTED_EMAIL not in repr(running)
    assert PLANTED_TOKEN not in repr(running)

    release.set()
    done = _wait_done(app.state.start_work)
    assert done["name"] == "cloud"
    assert done["running"] is False
    assert done["error"] is None
    assert done["result"]["ok"] is True
    assert done["result"]["signed_in"] is True
    assert all("https://" not in line for line in done["lines"])
    assert PLANTED_EMAIL not in repr(done)
    assert PLANTED_TOKEN not in repr(done)
    assert PLANTED_EMAIL not in response.text
    assert PLANTED_TOKEN not in response.text

    out = capsys.readouterr().out
    assert "https://sign-in.example.test/start" in out
    assert PLANTED_TOKEN not in out
    assert PLANTED_EMAIL not in out


def test_cloud_sign_in_refuses_while_other_work_is_going_on(monkeypatch) -> None:
    monkeypatch.setattr(routes_start_agent, "can_open_browser", lambda: True)
    release = threading.Event()
    blocker_started = threading.Event()

    def blocker(progress):
        progress("busy")
        blocker_started.set()
        assert release.wait(30), "Timed out waiting for work to be released"
        return {"ok": True}

    client, app = _client()
    assert app.state.start_work.start("models", blocker) is True
    assert blocker_started.wait(30), "Timed out waiting for blocking work to start"
    sign_in_calls: list[bool] = []
    monkeypatch.setattr(
        routes_start_agent,
        "sign_in",
        lambda *a, **k: sign_in_calls.append(True),
    )

    try:
        response = _post(
            client,
            routes_start_agent.CLOUD_CONNECT_PATH,
            {"page_token": TOKEN},
        )
        assert response.status_code == 409
        assert set(response.json()) == {"error"}
        assert "\n" not in response.json()["error"]
        assert sign_in_calls == []
        assert app.state.start_work.view()["name"] == "models"
        assert app.state.start_work.view()["running"] is True
    finally:
        release.set()
        _wait_done(app.state.start_work)


def test_cloud_sign_in_without_a_browser_asks_for_the_terminal_command(
    monkeypatch,
) -> None:
    monkeypatch.setattr(routes_start_agent, "can_open_browser", lambda: False)
    started: list[bool] = []
    monkeypatch.setattr(
        routes_start_agent,
        "sign_in",
        lambda *a, **k: started.append(True),
    )
    client, app = _client()

    response = _post(
        client,
        routes_start_agent.CLOUD_CONNECT_PATH,
        {"page_token": TOKEN},
    )

    assert 400 <= response.status_code < 500
    error = response.json()["error"]
    assert "snodo cloud login" in error
    assert "terminal" in error
    assert "\n" not in error
    assert started == []
    assert app.state.start_work.view() is None


def test_cloud_decline_remembers_the_no_and_keeps_other_memory(
    tmp_path, monkeypatch
) -> None:
    home = tmp_path / "snodo-home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    save_start(
        StartMemory(project="/tmp/project", starter="dotgap"),
        home,
    )
    client, _app = _client()

    response = _post(
        client,
        routes_start_agent.CLOUD_DECLINE_PATH,
        {"page_token": TOKEN},
    )

    assert response.status_code == 200
    saved = load_start(home)
    assert saved.cloud_offer_declined is True
    assert saved.project == "/tmp/project"
    assert saved.starter == "dotgap"


def test_planted_email_and_token_never_appear_in_an_answer(monkeypatch) -> None:
    monkeypatch.setenv("SNODO_HOME", "/tmp/snodo-home-test")

    def failing_connect(project, names):
        raise RuntimeError(
            f"could not connect for {PLANTED_EMAIL} with token={PLANTED_TOKEN}"
        )

    monkeypatch.setattr(routes_start_agent, "connect_agents", failing_connect)
    monkeypatch.setattr(
        routes_start_agent,
        "load_start",
        lambda *a, **k: SimpleNamespace(project="/tmp/project"),
    )
    client, _app = _client()
    response = _post(
        client,
        routes_start_agent.AGENTS_CONNECT_PATH,
        {"page_token": TOKEN, "names": ["Cursor"]},
    )
    assert 400 <= response.status_code < 500
    assert PLANTED_EMAIL not in response.text
    assert PLANTED_TOKEN not in response.text
    assert "\n" not in response.json()["error"]

    def failing_save(value, home=None):
        raise RuntimeError(
            f"could not save {PLANTED_EMAIL} token={PLANTED_TOKEN}"
        )

    monkeypatch.setattr(routes_start_agent, "save_start", failing_save)
    decline = _post(
        client,
        routes_start_agent.CLOUD_DECLINE_PATH,
        {"page_token": TOKEN},
    )
    assert 400 <= decline.status_code < 500
    assert PLANTED_EMAIL not in decline.text
    assert PLANTED_TOKEN not in decline.text
    assert "\n" not in decline.json()["error"]
