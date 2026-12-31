"""The Now route includes open orchestrator requests from each shown project."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from snodo.infrastructure.operator_requests import add_request
from snodo.infrastructure.session import SessionManager
from snodo.web.routes_now import build_now

NOW = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


def _project(path: Path, name: str, project_id: str) -> Path:
    path.mkdir(parents=True)
    snodo = path / ".snodo"
    snodo.mkdir()
    (snodo / "project.json").write_text(json.dumps({
        "id": project_id, "project.id": project_id, "scope": "remote",
    }), encoding="utf-8")
    return path


def test_answer_has_open_requests_of_each_project_oldest_first(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    manager = SessionManager()
    alpha = _project(tmp_path / "alpha", "alpha", "github.com/test/alpha")
    beta = _project(tmp_path / "beta", "beta", "github.com/test/beta")
    alpha_session = manager.create_session("producer", str(alpha))
    beta_session = manager.create_session("planner", str(beta))
    later = add_request(
        manager, alpha_session.session_id, "Cut the release", "release-orchestrator",
        command="snodo run --plan release", plan="release", task="cut-tag",
        now=NOW - timedelta(hours=1),
    )
    earlier = add_request(
        manager, beta_session.session_id, "Login is needed", "login-orchestrator",
        now=NOW - timedelta(hours=2),
    )

    result = build_now([
        SimpleNamespace(name="alpha", path=alpha),
        SimpleNamespace(name="beta", path=beta),
    ], NOW)

    assert result["requests"] == [
        {**earlier, "project": "beta"},
        {**later, "project": "alpha"},
    ]
    rows = {row["name"]: row for row in result["projects"]}
    assert rows["alpha"]["requests"] == [later]
    assert rows["beta"]["requests"] == [earlier]
    assert result["requests"][0]["text"] == "Login is needed"
    assert result["requests"][1]["command"] == "snodo run --plan release"


def test_answer_has_no_requests_when_reading_them_fails(tmp_path: Path, monkeypatch) -> None:
    project = _project(tmp_path / "project", "project", "github.com/test/project")

    def fail(*_args, **_kwargs):
        raise OSError("sessions unavailable")

    monkeypatch.setattr("snodo.web.routes_now.open_requests", fail)
    result = build_now([SimpleNamespace(name="project", path=project)], NOW)

    assert "requests" not in result
    assert "requests" not in result["projects"][0]
    assert result["projects"][0]["name"] == "project"
    assert result["window_hours"] == 24
