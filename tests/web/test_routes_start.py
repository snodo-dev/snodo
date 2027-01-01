"""Tests for wiring the getting-started routes into the real dashboard app."""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import time
from threading import Event

import pytest
from starlette.testclient import TestClient

from snodo.config import ConfigManager
from snodo.start import models_step
from snodo.start.memory import StartMemory, save_start
from snodo.start.models_step import CheckResult
from snodo.web import (
    app as dashboard_app,
    routes_start,
    routes_start_agent,
    routes_start_models,
    routes_start_project,
)
from snodo.web.start_work import StartWork

POST_PATHS = sorted(
    route.path
    for route in routes_start.routes
    if "POST" in {str(method).upper() for method in (route.methods or ())}
)

EXPECTED_VIEW_FIELDS = {
    "steps",
    "current",
    "access",
    "models",
    "starters",
    "project",
    "rules",
    "agents",
    "texts",
    "cloud",
}
EXPECTED_REQUEST_FIELDS = EXPECTED_VIEW_FIELDS | {
    "page_token",
    "work",
    "arrived",
    "home",
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    snodo_home = tmp_path / "snodo-home"
    user_home = tmp_path / "user-home"
    user_home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(snodo_home))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user_home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(user_home / ".gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for variable in (
        "CODEX_HOME",
        "CLAUDE_CONFIG_DIR",
        "COPILOT_HOME",
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
        "EMAIL",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "NVIDIA_API_KEY",
        "GEMINI_API_KEY",
        "CLOUDFLARE_API_KEY",
        "DEEPSEEK_API_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)
    return {
        "tmp": tmp_path,
        "home": user_home,
        "snodo_home": snodo_home,
    }


@pytest.fixture
def application():
    return dashboard_app.create_app([])


@pytest.fixture
def client(application):
    with TestClient(application, base_url="http://localhost") as test_client:
        yield test_client


def _wait_done(work: StartWork, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = work.view()
        if view is not None and not view["running"]:
            return view
        time.sleep(0.01)
    raise AssertionError(f"Timed out after {timeout}s waiting for start work to finish: {work.view()!r}")


def _step(view: dict, step_id: str) -> dict:
    return next(item for item in view["steps"] if item["id"] == step_id)


def _run_git(cwd: Path, *args: str):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )


def _configure_identity(home: Path) -> None:
    _run_git(home, "config", "--global", "user.name", "Test Person")
    _run_git(home, "config", "--global", "user.email", "test@example.com")


def test_app_has_all_start_routes_and_one_shared_start_work(application):
    expected = (
        {routes_start.START_PATH}
        | {route.path for route in routes_start_models.routes}
        | {route.path for route in routes_start_project.routes}
        | {route.path for route in routes_start_agent.routes}
    )
    assert {route.path for route in routes_start.routes} == expected
    assert isinstance(application.state.start_work, StartWork)

    other = dashboard_app.create_app([])
    assert isinstance(other.state.start_work, StartWork)
    assert other.state.start_work is not application.state.start_work


def test_write_paths_come_from_the_start_route_lists():
    post_paths = {
        route.path
        for route in (
            routes_start_models.routes
            + routes_start_project.routes
            + routes_start_agent.routes
        )
        if "POST" in route.methods
    }
    assert set(POST_PATHS) == post_paths
    assert len(POST_PATHS) == 9
    assert dashboard_app._WRITE_PATHS == (
        dashboard_app._PROTOCOL_WRITE_PATHS
        | dashboard_app._CONFIG_WRITE_PATHS
        | post_paths
    )
    assert routes_start.START_PATH not in dashboard_app._WRITE_PATHS


@pytest.mark.parametrize("path", POST_PATHS)
def test_every_post_route_refuses_another_origin(client, application, path):
    response = client.post(
        path,
        json={"page_token": application.state.page_token},
        headers={"origin": "http://evil.example"},
    )
    assert response.status_code == 403
    assert "Invalid Origin" in response.text


@pytest.mark.parametrize("path", POST_PATHS)
def test_every_post_route_refuses_a_wrong_content_type(client, path):
    response = client.post(
        path,
        content=b'{"page_token": "x"}',
        headers={"content-type": "text/plain"},
    )
    assert response.status_code == 415
    assert "JSON" in response.text


@pytest.mark.parametrize("path", POST_PATHS)
def test_every_post_route_refuses_a_foreign_host(client, application, path):
    response = client.post(
        path,
        json={"page_token": application.state.page_token},
        headers={"host": "evil.example"},
    )
    assert response.status_code == 400
    assert "Invalid Host" in response.text


@pytest.mark.parametrize("path", POST_PATHS)
def test_every_post_route_refuses_a_missing_token(client, path):
    response = client.post(path, json={})
    assert response.status_code == 403
    assert response.json() == {"error": "Invalid page token."}


def test_get_start_answers_the_view_with_its_extra_fields(client, application, env):
    started = time.monotonic()
    response = client.get("/api/start")
    elapsed = time.monotonic() - started

    assert response.status_code == 200
    body = response.json()
    assert set(body) == EXPECTED_REQUEST_FIELDS
    assert body["page_token"] == application.state.page_token
    assert body["work"] is None
    assert body["arrived"] is None
    assert body["home"] == str(env["home"])
    assert [item["id"] for item in body["steps"]] == [
        "model_access",
        "models",
        "project",
        "house_rules",
        "your_agent",
        "watch",
    ]
    assert body["current"] == "model_access"
    assert body["project"] is None
    assert body["rules"] is None
    assert body["agents"] == []
    assert body["texts"] is None
    assert body["cloud"] == {"on": False, "declined": False}
    assert elapsed < 1.0


def test_get_start_reports_the_first_task_arrival(env):
    project = env["tmp"] / "project"
    job = project / ".snodo" / "jobs" / "j_first"
    job.mkdir(parents=True)
    (job / "task.json").write_text(
        json.dumps({"description": "Add a greeting to the page"}),
        encoding="utf-8",
    )
    (job / "state.json").write_text(
        json.dumps({"status": "running"}),
        encoding="utf-8",
    )
    (job / "inflight.json").write_text(
        json.dumps({"calls": [{"role": "coder", "started_at": 1.0}]}),
        encoding="utf-8",
    )
    save_start(StartMemory(project=str(project)), env["snodo_home"])

    with TestClient(
        dashboard_app.create_app([]), base_url="http://localhost"
    ) as client:
        body = client.get("/api/start").json()

    arrived = body["arrived"]
    assert arrived is not None
    assert arrived["text"] == "Add a greeting to the page"
    assert [stage["state"] for stage in arrived["stages"]] == [
        "done",
        "now",
        "later",
        "later",
    ]


def test_get_start_shows_the_state_of_background_work(client, application):
    started = Event()
    release = Event()

    def job(progress):
        progress("checking a stand-in model")
        started.set()
        assert release.wait(30), "Timed out waiting for work to be released"
        return {"ok": True}

    assert application.state.start_work.start("check", job) is True
    try:
        assert started.wait(30), "Timed out waiting for work to start"
        running = client.get("/api/start").json()["work"]
        assert running == {
            "name": "check",
            "running": True,
            "lines": ["checking a stand-in model"],
            "result": None,
            "error": None,
        }
    finally:
        release.set()

    done = _wait_done(application.state.start_work)
    assert done["running"] is False
    assert done["result"] == {"ok": True}
    assert client.get("/api/start").json()["work"] == done


def test_get_start_leaves_out_a_slow_arrival(env, monkeypatch):
    project = env["tmp"] / "slow-project"
    project.mkdir()
    save_start(StartMemory(project=str(project)), env["snodo_home"])

    def slow_arrival(_project):
        time.sleep(1.5)
        return {"text": "too late", "stages": []}

    monkeypatch.setattr(routes_start, "read_arrival", slow_arrival)
    with TestClient(
        dashboard_app.create_app([]), base_url="http://localhost"
    ) as client:
        started = time.monotonic()
        response = client.get("/api/start")
        elapsed = time.monotonic() - started

    assert response.status_code == 200
    assert response.json()["arrived"] is None
    assert elapsed < 1.0


def test_get_start_leaves_out_a_slow_view(monkeypatch):
    def slow_view():
        time.sleep(1.5)
        return {"steps": [{"id": "too-slow"}]}

    monkeypatch.setattr(routes_start, "build_start_view", slow_view)
    with TestClient(
        dashboard_app.create_app([]), base_url="http://localhost"
    ) as client:
        started = time.monotonic()
        response = client.get("/api/start")
        elapsed = time.monotonic() - started

    assert response.status_code == 200
    body = response.json()
    assert set(body) == EXPECTED_REQUEST_FIELDS
    assert body["steps"] == []
    assert elapsed < 1.0


@pytest.mark.timeout(180)
def test_empty_home_to_project_with_house_rules_and_stand_in_models(env, monkeypatch):
    _configure_identity(env["home"])
    application = dashboard_app.create_app([])
    with TestClient(application, base_url="http://localhost") as client:
        first = client.get("/api/start").json()
        token = first["page_token"]
        assert first["project"] is None
        assert first["current"] == "model_access"
        assert _step(first, "model_access")["done"] is False

        ConfigManager(config_dir=env["snodo_home"]).add_key(
            "openai", "sk-stand-in-not-a-real-key"
        )

        def stand_in_check(*_args, **_kwargs):
            models_step.remember_models_check()
            return CheckResult(ok=True, remembered=True, roles=())

        monkeypatch.setattr(routes_start_models, "config_findings", lambda *a, **k: ())
        monkeypatch.setattr(routes_start_models, "check_models", stand_in_check)
        monkeypatch.setattr(
            routes_start_models, "configured_model_choices", lambda *a, **k: ()
        )

        chosen_models = client.post(
            routes_start_models.CHOOSE_PATH,
            json={
                "page_token": token,
                "model": "openai/stand-in",
                "roles": ["coder", "validator", "classifier"],
            },
        )
        assert chosen_models.status_code == 202
        assert _wait_done(application.state.start_work)["result"]["ok"] is True

        after_models = client.get("/api/start").json()
        assert _step(after_models, "model_access")["done"] is True
        assert _step(after_models, "models")["done"] is True

        chosen_project = client.post(
            routes_start_project.CHOOSE_PATH,
            json={"page_token": token, "folder": "~/dotgap", "starter": "dotgap"},
        )
        assert chosen_project.status_code == 200
        assert chosen_project.json()["project"]["starter"] == "dotgap"

        rules = client.post(
            routes_start_project.SET_UP_PATH,
            json={"page_token": token, "trusted": True},
        )
        assert rules.status_code == 200
        assert rules.json()["set_up"] is True

        final = client.get("/api/start").json()
        destination = (env["home"] / "dotgap").resolve()
        assert final["project"]["path"] == str(destination)
        assert final["rules"]["set_up"] is True
        assert _step(final, "project")["done"] is True
        assert _step(final, "house_rules")["done"] is True
        assert any(project.name == "dotgap" for project in application.state.projects)


def test_serve_can_open_the_start_page(monkeypatch):
    bound = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    bound.bind(("127.0.0.1", 0))
    bound.listen(socket.SOMAXCONN)
    port = bound.getsockname()[1]
    opened: list[str] = []
    servers: list[object] = []

    class StandInServer:
        def __init__(self, config):
            self.config = config
            self.sockets: list[socket.socket] = []
            servers.append(self)

        def run(self, sockets):
            self.sockets = list(sockets)

    monkeypatch.setattr(dashboard_app, "_bind_socket", lambda _port=None: bound)
    monkeypatch.setattr(
        dashboard_app, "_offer_browser", lambda url, *_args: opened.append(url)
    )
    monkeypatch.setattr(dashboard_app.uvicorn, "Server", StandInServer)
    try:
        dashboard_app.serve([], on_ready=lambda _address: None, page="#/start")
        assert opened == [f"http://127.0.0.1:{port}#/start"]
    finally:
        for server in servers:
            for sock in server.sockets:
                sock.close()
        if bound.fileno() != -1:
            bound.close()
