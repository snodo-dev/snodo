"""Tests for the read-only dashboard Stats route."""

from types import SimpleNamespace

from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from snodo.web import routes_stats


def test_stats_handler_returns_each_project_and_merged_stats(monkeypatch) -> None:
    parts = {
        "/one": {"window_days": 7, "models": [{"model": "m", "calls": 2}], "totals": {"calls": 2}},
        "/two": {"window_days": 7, "models": [{"model": "m", "calls": 3}], "totals": {"calls": 3}},
    }
    monkeypatch.setattr(routes_stats, "model_stats", lambda path, days: parts[str(path)])
    monkeypatch.setattr(routes_stats, "merge_model_stats", lambda values: {"parts": values})
    app = Starlette(routes=[Route("/stats", routes_stats.handler, methods=["GET"])])
    app.state.projects = [SimpleNamespace(name=name, path=f"/{name}") for name in ("one", "two")]

    response = TestClient(app).get("/stats?days=30")

    assert response.status_code == 200
    assert response.json() == {
        "window_days": 30,
        "projects": [{"name": "one", "stats": parts["/one"]}, {"name": "two", "stats": parts["/two"]}],
        "totals": {"parts": [parts["/one"], parts["/two"]]},
    }
    assert response.headers["content-type"].startswith("application/json")


def test_stats_handler_rejects_invalid_days() -> None:
    app = Starlette(routes=[Route("/stats", routes_stats.handler, methods=["GET"])])
    app.state.projects = []
    client = TestClient(app)
    assert client.get("/stats?days=5").status_code == 400
    assert client.get("/stats?days=45").status_code == 400


def test_stats_handler_wrong_method_is_not_allowed() -> None:
    app = Starlette(routes=[Route("/stats", routes_stats.handler, methods=["GET", "POST"])])
    app.state.projects = []
    assert TestClient(app).post("/stats").status_code == 405


def test_stats_handler_merges_actual_stats_across_projects(monkeypatch) -> None:
    monkeypatch.setattr(routes_stats, "model_stats", lambda path, days: {
        "window_days": days,
        "models": [{"model": "coder", "calls": 1, "input_tokens": 10, "output_tokens": 4,
                    "cache_read_tokens": 2, "model_seconds": 2.0, "landed": 1,
                    "first_try_landed": 1, "cost": 0.25, "estimated_cost_calls": 1,
                    "providers": [str(path)], "roles": ["coder"]}],
        "totals": {"calls": 1}, "by_day": [{"date": "2026-12-09", "input_tokens": 10, "output_tokens": 4}],
        "notes": ["0 landed tasks had no coder record and are not attributed."],
    })
    app = Starlette(routes=[Route("/stats", routes_stats.handler, methods=["GET"])])
    app.state.projects = [SimpleNamespace(name=name, path=f"/{name}") for name in ("one", "two")]

    result = TestClient(app).get("/stats").json()

    assert [project["name"] for project in result["projects"]] == ["one", "two"]
    model = result["totals"]["models"][0]
    assert model["calls"] == 2
    assert model["input_tokens"] == 20
    assert model["output_tokens"] == 8
    assert model["landed"] == 2
    assert model["providers"] == ["/one", "/two"]
    assert result["totals"]["by_day"] == [{"date": "2026-12-09", "input_tokens": 20, "output_tokens": 8}]
    assert model["estimated_cost_calls"] == 2
    assert result["totals"]["totals"]["estimated_cost_calls"] == 2
    assert "first_token_seconds" not in model
    assert result["totals"]["notes"] == ["0 landed tasks had no coder record and are not attributed."]


def test_stats_handler_filters_to_chosen_project(monkeypatch) -> None:
    parts = {
        "/one": {"window_days": 7, "models": [{"model": "m", "calls": 2}], "totals": {"calls": 2}},
        "/two": {"window_days": 7, "models": [{"model": "m", "calls": 3}], "totals": {"calls": 3}},
    }
    monkeypatch.setattr(routes_stats, "model_stats", lambda path, days: parts[str(path)])
    monkeypatch.setattr(routes_stats, "merge_model_stats", lambda values: {"parts": values})
    app = Starlette(routes=[Route("/stats", routes_stats.handler, methods=["GET"])])
    app.state.projects = [SimpleNamespace(name=name, path=f"/{name}") for name in ("one", "two")]
    client = TestClient(app)

    both = client.get("/stats").json()
    assert [row["name"] for row in both["projects"]] == ["one", "two"]
    assert both["totals"] == {"parts": [parts["/one"], parts["/two"]]}

    chosen = client.get("/stats?project=two").json()
    assert chosen["projects"] == [{"name": "two", "stats": parts["/two"]}]
    assert chosen["totals"] == {"parts": [parts["/two"]]}

    missing = client.get("/stats?project=missing")
    assert missing.status_code == 404
    assert missing.json()["error"]
