"""Tests for the getting-started project and house-rules write routes."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from snodo.start.memory import load_start
from snodo.web import routes_start_project
from snodo.web.projects import Project

TOKEN = "page-token-123"


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "snodo-home"
    fake_home = tmp_path / "user-home"
    fake_home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake_home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(fake_home / ".gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for variable in (
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
        "EMAIL",
    ):
        monkeypatch.delenv(variable, raising=False)
    return {"snodo_home": home, "home": fake_home}


def _run_git(cwd, *args, check=True):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )


def _configure_identity(home: Path) -> None:
    _run_git(home, "config", "--global", "user.name", "Test Person")
    _run_git(home, "config", "--global", "user.email", "test@example.com")


def _make_repo(path: Path, *, commit: bool = True) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _run_git(path, "init", "-b", "main")
    _run_git(path, "config", "user.name", "Test Person")
    _run_git(path, "config", "user.email", "test@example.com")
    if commit:
        (path / "README.md").write_text("# Test\n", encoding="utf-8")
        _run_git(path, "add", "-A")
        _run_git(path, "commit", "-m", "Initial commit")
    return path


def _client() -> tuple[TestClient, Starlette]:
    app = Starlette(routes=routes_start_project.routes)
    app.state.projects = []
    app.state.page_token = TOKEN
    return TestClient(app, base_url="http://localhost"), app


def _post(client: TestClient, path: str, body: dict, *, token: str | None = TOKEN):
    payload = dict(body)
    if token is not None:
        payload["page_token"] = token
    return client.post(path, json=payload)


def _make_ready_repo(env, base: Path, name: str = "project") -> Path:
    _configure_identity(env["home"])
    repo = _make_repo(base / name)
    return repo


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (routes_start_project.CHECK_PATH, {"folder": "."}),
        (routes_start_project.CHOOSE_PATH, {"folder": "."}),
        (routes_start_project.SET_UP_PATH, {"trusted": True}),
    ],
)
def test_each_route_refuses_missing_and_wrong_token(tmp_path, monkeypatch, path, body):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    client, _ = _client()

    missing = _post(client, path, body, token=None)
    wrong = _post(client, path, body, token="not-the-token")

    for response in (missing, wrong):
        assert response.status_code == 403
        assert response.json() == routes_start_project.INVALID_TOKEN_BODY


@pytest.mark.timeout(180)
def test_starter_is_created_in_temporary_home_and_existing_folder_is_kept(env, tmp_path):
    _configure_identity(env["home"])
    client, app = _client()
    destination = env["home"] / "dotgap"

    response = _post(
        client,
        routes_start_project.CHOOSE_PATH,
        {"folder": "~/dotgap", "starter": "dotgap"},
    )

    assert response.status_code == 200
    project = response.json()["project"]
    assert project["path"] == str(destination.resolve())
    assert project["starter"] == "dotgap"
    assert project["checks"]
    assert all(check["ok"] for check in project["checks"])
    assert (destination / "README.md").is_file() or any(destination.iterdir())
    memory = load_start(env["snodo_home"])
    assert memory.project == str(destination.resolve())
    assert memory.starter == "dotgap"

    occupied = env["home"] / "occupied"
    occupied.mkdir()
    (occupied / "keep.txt").write_text("mine\n", encoding="utf-8")
    refused = _post(
        client,
        routes_start_project.CHOOSE_PATH,
        {"folder": str(occupied), "starter": "dotgap"},
    )
    assert 400 <= refused.status_code <= 499
    assert isinstance(refused.json()["error"], str)
    assert (occupied / "keep.txt").read_text(encoding="utf-8") == "mine\n"
    assert not (occupied / ".git").exists()



@pytest.mark.timeout(120)
def test_own_project_without_commit_then_with_commit(env, tmp_path):
    _configure_identity(env["home"])
    repo = _make_repo(tmp_path / "own-project", commit=False)
    client, _ = _client()

    chosen = _post(client, routes_start_project.CHOOSE_PATH, {"folder": str(repo)})
    assert chosen.status_code == 200
    project = chosen.json()["project"]
    assert project["path"] == str(repo.resolve())
    assert project["starter"] is None
    commit_check = next(
        check for check in project["checks"]
        if check["sentence"] == "This repository has no commits yet."
    )
    assert commit_check["ok"] is False
    assert commit_check["commands"]

    checked = _post(client, routes_start_project.CHECK_PATH, {"folder": str(repo)})
    assert checked.status_code == 200
    assert any(
        check["sentence"] == "This repository has no commits yet." and not check["ok"]
        for check in checked.json()["checks"]
    )
    assert load_start(env["snodo_home"]).project == str(repo.resolve())

    (repo / "README.md").write_text("# Test\n", encoding="utf-8")
    _run_git(repo, "add", "-A")
    _run_git(repo, "commit", "-m", "Initial commit")

    after = _post(client, routes_start_project.CHECK_PATH, {"folder": str(repo)})
    assert after.status_code == 200
    checks = after.json()["checks"]
    assert all(check["ok"] for check in checks)
    assert not any(
        check["sentence"] == "This repository has no commits yet."
        for check in checks
    )


@pytest.mark.parametrize("kind", ["home", "root", "hidden"])
def test_each_kind_of_refused_folder_is_rejected(env, tmp_path, kind):
    _configure_identity(env["home"])
    client, _ = _client()
    if kind == "home":
        folder = env["home"]
    elif kind == "root":
        folder = Path("/")
    else:
        folder = tmp_path / ".hidden-project"
        folder.mkdir()

    for path, body in (
        (routes_start_project.CHECK_PATH, {"folder": str(folder)}),
        (routes_start_project.CHOOSE_PATH, {"folder": str(folder)}),
    ):
        response = _post(client, path, body)
        assert 400 <= response.status_code <= 499
        assert isinstance(response.json().get("error"), str)
        assert response.json()["error"]
    assert load_start(env["snodo_home"]).project is None


def test_tilde_folder_is_understood_for_check(env, tmp_path):
    _configure_identity(env["home"])
    client, _ = _client()

    response = _post(
        client,
        routes_start_project.CHECK_PATH,
        {"folder": "~/not-created-yet"},
    )

    assert response.status_code == 200
    assert response.json()["checks"]
    assert not (env["home"] / "not-created-yet").exists()


@pytest.mark.timeout(180)
def test_trust_question_only_true_writes_and_dashboard_gets_the_project(env, tmp_path):
    _configure_identity(env["home"])
    repo = _make_repo(tmp_path / "rules-project")
    client, app = _client()
    chosen = _post(client, routes_start_project.CHOOSE_PATH, {"folder": str(repo)})
    assert chosen.status_code == 200
    protocol_file = repo / ".snodo" / "protocol.yml"

    for trusted in (False, "true"):
        response = _post(
            client,
            routes_start_project.SET_UP_PATH,
            {"trusted": trusted},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["set_up"] is False
        assert isinstance(body["sentence"], str)
        assert not protocol_file.exists()
        assert not (repo / ".snodo").exists()
        assert app.state.projects == []

    accepted = _post(
        client,
        routes_start_project.SET_UP_PATH,
        {"trusted": True, "test_command": "python -m pytest"},
    )
    assert accepted.status_code == 200
    body = accepted.json()
    assert body["set_up"] is True
    assert isinstance(body["sentence"], str)
    assert protocol_file.is_file()
    assert "python -m pytest" in protocol_file.read_text(encoding="utf-8")
    assert [path.name for path in (repo / ".snodo").iterdir() if path.name == "protocol.yml"]
    assert [project.path for project in app.state.projects] == [repo.resolve()]
    assert app.state.projects[0] == Project(repo.resolve().name, repo.resolve())


def test_set_up_without_a_chosen_project_is_refused(env, tmp_path):
    client, _ = _client()

    response = _post(
        client,
        routes_start_project.SET_UP_PATH,
        {"trusted": True},
    )

    assert 400 <= response.status_code <= 499
    assert isinstance(response.json().get("error"), str)
