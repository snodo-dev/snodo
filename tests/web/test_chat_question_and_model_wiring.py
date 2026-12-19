"""Tests that the real dashboard app serves the chat question and model routes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from snodo.web import app as dashboard_app
from snodo.web import routes_chat, routes_chat_models
from snodo.web.projects import Project

TOKEN = "page-token-wiring"


def _write_question(root: Path, question_id: str, *, created: float | int = 1_700_000_000) -> Path:
    directory = root / ".snodo" / "questions"
    directory.mkdir(parents=True, exist_ok=True)
    record = {
        "id": question_id,
        "created": created,
        "questions": [
            {
                "question": "Which branch?",
                "header": "Branch",
                "options": [{"label": "main"}, {"label": "next"}],
            }
        ],
    }
    path = directory / f"{question_id}.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def _headers(token: str = TOKEN, **extra: str) -> dict[str, str]:
    return {routes_chat.PAGE_TOKEN_HEADER: token, **extra}


@pytest.fixture
def app(tmp_path: Path):
    application = dashboard_app.create_app([Project("demo", tmp_path)])
    application.state.page_token = TOKEN
    return application


@pytest.fixture
def client(app):
    with TestClient(app, base_url="http://localhost") as test_client:
        yield test_client


def test_models_route_answers_403_without_token_and_200_with_token(client, monkeypatch):
    mapping = {
        "models": [
            {
                "ref": "anthropic/claude-sonnet-4-5",
                "providerID": "anthropic",
                "modelID": "claude-sonnet-4-5",
            }
        ],
        "default": "anthropic/claude-sonnet-4-5",
    }
    monkeypatch.setattr(routes_chat_models, "get_chat_models", lambda: mapping)

    denied = client.get("/api/chat/models")
    assert denied.status_code == 403
    assert denied.json() == routes_chat.TOKEN_ERROR_BODY

    allowed = client.get("/api/chat/models", headers=_headers())
    assert allowed.status_code == 200
    assert allowed.json() == mapping


def test_questions_route_lists_a_pending_question(client, tmp_path: Path):
    _write_question(tmp_path, "question_one", created=100)
    _write_question(tmp_path, "question_late", created=200)

    response = client.get(
        "/api/chat/questions",
        params={"project": "demo"},
        headers=_headers(),
    )

    assert response.status_code == 200
    assert [record["id"] for record in response.json()["questions"]] == [
        "question_one",
        "question_late",
    ]


def test_answer_route_records_answer_with_same_origin_json_and_token(client, tmp_path: Path):
    _write_question(tmp_path, "question_one")

    response = client.post(
        "/api/chat/questions/answer",
        json={"project": "demo", "id": "question_one", "answers": [["main"]]},
        headers=_headers(origin="http://localhost"),
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    answer_path = tmp_path / ".snodo" / "questions" / "question_one.answer.json"
    assert json.loads(answer_path.read_text(encoding="utf-8")) == {
        "id": "question_one",
        "answers": [["main"]],
        "declined": False,
    }


def test_answer_route_rejects_foreign_origin_with_403(client, tmp_path: Path):
    _write_question(tmp_path, "question_one")

    response = client.post(
        "/api/chat/questions/answer",
        json={"project": "demo", "id": "question_one", "answers": [["main"]]},
        headers=_headers(origin="http://evil.example"),
    )

    assert response.status_code == 403
    assert "Invalid Origin" in response.text
    assert not (tmp_path / ".snodo" / "questions" / "question_one.answer.json").exists()


def test_answer_route_rejects_non_json_body_with_415(client, tmp_path: Path):
    _write_question(tmp_path, "question_one")

    response = client.post(
        "/api/chat/questions/answer",
        content=b"not-json",
        headers=_headers(),
    )

    assert response.status_code == 415
    assert "JSON" in response.text
    assert not (tmp_path / ".snodo" / "questions" / "question_one.answer.json").exists()


def test_post_to_similar_path_outside_chat_prefix_still_gets_405(client):
    response = client.post(
        "/api/chatty/questions/answer",
        json={"project": "demo", "id": "question_one", "answers": [["main"]]},
        headers=_headers(),
    )

    assert response.status_code == 405
    assert "Method not allowed" in response.text
