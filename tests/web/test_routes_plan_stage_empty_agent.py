"""The stage endpoint accepts an empty agent for plan, wave and task stages."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.routing import Route
from starlette.testclient import TestClient

from snodo.web import routes_plan_stage


@pytest.mark.parametrize("kind", ["plan", "wave", "task"])
def test_empty_agent_is_treated_as_missing(monkeypatch, tmp_path: Path, kind: str) -> None:
    seen = {}

    def build(path, name, stage_kind, ref, agent):
        seen["agent"] = agent
        return {"kind": stage_kind, "ref": ref}

    monkeypatch.setattr(routes_plan_stage, "build_stage_detail", build)
    app = Starlette(routes=[Route("/api/plan/stage", routes_plan_stage.handler)])
    app.state.projects = [SimpleNamespace(name="alpha", path=tmp_path)]
    params = {"project": "alpha", "plan": "example", "kind": kind, "ref": "1", "agent": ""}
    response = TestClient(app).get("/api/plan/stage", params=params)
    assert response.status_code == 200
    assert seen["agent"] is None
