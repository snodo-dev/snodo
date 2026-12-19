"""Tests for the guarded dashboard question routes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.testclient import TestClient

from snodo.web import routes_chat, routes_chat_questions
from snodo.web.projects import Project

TOKEN = "page-token-123"
_SECRET = "exception-detail-secret"


def _write_question(
    root: Path,
    question_id: str,
    *,
    created: float | int = 1_700_000_000,
    questions: list[dict[str, Any]] | None = None,
) -> Path:
    directory = root / ".snodo" / "questions"
    directory.mkdir(parents=True, exist_ok=True)
    record = {
        "id": question_id,
        "created": created,
        "questions": questions
        if questions is not None
        else [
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


def _client(root: Path) -> TestClient:
    app = Starlette(routes=routes_chat_questions.chat_question_routes())
    app.state.projects = [Project("demo", root)]
    app.state.page_token = TOKEN
    return TestClient(app, base_url="http://localhost")


def _headers(token: str = TOKEN) -> dict[str, str]:
    return {routes_chat.PAGE_TOKEN_HEADER: token}


def _answer_payload(question_id: str = "question_one") -> dict[str, Any]:
    return {
        "project": "demo",
        "id": question_id,
        "answers": [["main"]],
    }


def test_listing_returns_pending_questions_oldest_first(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_late", created=300)
    _write_question(
        tmp_path,
        "question_early",
        created=100,
        questions=[{"question": "Proceed?", "multiple": True}],
    )
    _write_question(tmp_path, "question_done", created=50)
    (tmp_path / ".snodo" / "questions" / "question_done.answer.json").write_text(
        json.dumps({"id": "question_done", "answers": [["yes"]], "declined": False}),
        encoding="utf-8",
    )
    client = _client(tmp_path)

    response = client.get(
        "/api/chat/questions",
        params={"project": "demo"},
        headers=_headers(),
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"questions"}
    assert [record["id"] for record in body["questions"]] == [
        "question_early",
        "question_late",
    ]
    assert body["questions"][0] == {
        "id": "question_early",
        "created": 100,
        "questions": [{"question": "Proceed?", "multiple": True}],
    }
    assert str(tmp_path) not in response.text


def test_answer_records_once_and_second_call_is_conflict(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_one")
    client = _client(tmp_path)

    first = client.post(
        "/api/chat/questions/answer",
        json=_answer_payload("question_one"),
        headers=_headers(),
    )

    assert first.status_code == 200
    assert first.json() == {"ok": True}
    answer_path = tmp_path / ".snodo" / "questions" / "question_one.answer.json"
    assert json.loads(answer_path.read_text(encoding="utf-8")) == {
        "id": "question_one",
        "answers": [["main"]],
        "declined": False,
    }

    second = client.post(
        "/api/chat/questions/answer",
        json={**_answer_payload("question_one"), "answers": [["next"]]},
        headers=_headers(),
    )
    assert second.status_code == 409
    assert second.json() == routes_chat_questions.ALREADY_ANSWERED_BODY
    assert json.loads(answer_path.read_text(encoding="utf-8"))["answers"] == [["main"]]
    assert str(tmp_path) not in second.text


def test_declined_answer_is_recorded(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_declined")
    client = _client(tmp_path)

    response = client.post(
        "/api/chat/questions/answer",
        json={
            "project": "demo",
            "id": "question_declined",
            "answers": [],
            "declined": True,
        },
        headers=_headers(),
    )

    assert response.status_code == 200
    answer_path = tmp_path / ".snodo" / "questions" / "question_declined.answer.json"
    assert json.loads(answer_path.read_text(encoding="utf-8"))["declined"] is True


def test_missing_or_wrong_token_is_refused_on_both_routes_and_writes_nothing(
    tmp_path: Path,
) -> None:
    _write_question(tmp_path, "question_one")
    client = _client(tmp_path)
    answer_path = tmp_path / ".snodo" / "questions" / "question_one.answer.json"

    for headers in ({}, _headers("wrong")):
        listing = client.get(
            "/api/chat/questions",
            params={"project": "demo"},
            headers=headers,
        )
        assert listing.status_code == 403
        assert listing.json() == routes_chat.TOKEN_ERROR_BODY

        answering = client.post(
            "/api/chat/questions/answer",
            json=_answer_payload("question_one"),
            headers=headers,
        )
        assert answering.status_code == 403
        assert answering.json() == routes_chat.TOKEN_ERROR_BODY

    assert not answer_path.exists()
    assert str(tmp_path) not in listing.text
    assert str(tmp_path) not in answering.text


def test_unknown_project_gets_404(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_one")
    client = _client(tmp_path)

    listing = client.get(
        "/api/chat/questions",
        params={"project": "missing"},
        headers=_headers(),
    )
    assert listing.status_code == 404
    assert listing.json() == routes_chat_questions.UNKNOWN_PROJECT_BODY

    answering = client.post(
        "/api/chat/questions/answer",
        json={**_answer_payload("question_one"), "project": "missing"},
        headers=_headers(),
    )
    assert answering.status_code == 404
    assert answering.json() == routes_chat_questions.UNKNOWN_PROJECT_BODY
    assert not (tmp_path / ".snodo" / "questions" / "question_one.answer.json").exists()
    assert str(tmp_path) not in listing.text
    assert str(tmp_path) not in answering.text


def test_invalid_body_gets_400_and_writes_nothing(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_one")
    client = _client(tmp_path)
    answer_path = tmp_path / ".snodo" / "questions" / "question_one.answer.json"

    bodies: list[tuple[str, bytes | dict[str, Any]]] = [
        ("not-json", b"not-json"),
        ("array", json.dumps([]).encode("utf-8")),
        ("null", b"null"),
        ("missing-fields", {}),
        ("bad-project-type", {"project": 1, "id": "question_one", "answers": [["main"]]}),
        ("bad-answers", {"project": "demo", "id": "question_one", "answers": "main"}),
        ("wrong-count", {"project": "demo", "id": "question_one", "answers": []}),
        ("bad-declined", {
            "project": "demo",
            "id": "question_one",
            "answers": [["main"]],
            "declined": "yes",
        }),
    ]
    for label, body in bodies:
        if isinstance(body, (bytes, bytearray)):
            response = client.post(
                "/api/chat/questions/answer",
                content=bytes(body),
                headers=_headers(),
            )
        else:
            response = client.post(
                "/api/chat/questions/answer",
                json=body,
                headers=_headers(),
            )
        assert response.status_code == 400, label
        assert response.json() == routes_chat_questions.INVALID_ANSWER_BODY, label
        assert str(tmp_path) not in response.text

    too_large = json.dumps(
        {"project": "demo", "id": "question_one", "answers": [["x" * 200_000]]}
    ).encode("utf-8")
    assert len(too_large) > routes_chat_questions.MAX_BODY_BYTES
    oversized = client.post(
        "/api/chat/questions/answer",
        content=too_large,
        headers=_headers(),
    )
    assert oversized.status_code == 400
    assert oversized.json() == routes_chat_questions.INVALID_ANSWER_BODY
    assert oversized.json()["error"] == "Invalid answer."

    assert not answer_path.exists()


def test_unknown_question_id_gets_404(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_one")
    client = _client(tmp_path)

    response = client.post(
        "/api/chat/questions/answer",
        json=_answer_payload("question_absent"),
        headers=_headers(),
    )

    assert response.status_code == 404
    assert response.json() == routes_chat_questions.UNKNOWN_QUESTION_BODY
    assert not (tmp_path / ".snodo" / "questions" / "question_absent.answer.json").exists()
    assert str(tmp_path) not in response.text


def test_internal_errors_are_fixed_and_never_leak_paths_or_exception_text(
    tmp_path: Path, monkeypatch
) -> None:
    _write_question(tmp_path, "question_one")
    client = _client(tmp_path)

    def fail_pending(root: Any) -> list[dict[str, Any]]:
        raise RuntimeError(f"failed in {root} {_SECRET}")

    monkeypatch.setattr(routes_chat_questions, "pending_questions", fail_pending)
    listing = client.get(
        "/api/chat/questions",
        params={"project": "demo"},
        headers=_headers(),
    )
    assert listing.status_code == 500
    assert listing.json() == routes_chat_questions.ERROR_BODY

    def fail_answer(root: Any, question_id: str, answers: Any, declined: bool = False) -> str:
        raise RuntimeError(f"failed in {root} {_SECRET}")

    monkeypatch.setattr(routes_chat_questions, "answer_question", fail_answer)
    answering = client.post(
        "/api/chat/questions/answer",
        json=_answer_payload("question_one"),
        headers=_headers(),
    )
    assert answering.status_code == 500
    assert answering.json() == routes_chat_questions.ERROR_BODY

    for response in (listing, answering):
        assert str(tmp_path) not in response.text
        assert _SECRET not in response.text
        assert "RuntimeError" not in response.text


def test_error_bodies_contain_no_path_or_exception_text(tmp_path: Path) -> None:
    _write_question(tmp_path, "question_one")
    client = _client(tmp_path)

    responses = [
        client.get("/api/chat/questions", params={"project": "demo"}),
        client.get(
            "/api/chat/questions",
            params={"project": "missing"},
            headers=_headers(),
        ),
        client.post(
            "/api/chat/questions/answer",
            content=b"not-json",
            headers=_headers(),
        ),
        client.post(
            "/api/chat/questions/answer",
            json=_answer_payload("question_absent"),
            headers=_headers(),
        ),
    ]
    client.post(
        "/api/chat/questions/answer",
        json=_answer_payload("question_one"),
        headers=_headers(),
    )
    responses.append(
        client.post(
            "/api/chat/questions/answer",
            json=_answer_payload("question_one"),
            headers=_headers(),
        )
    )

    expected = [403, 404, 400, 404, 409]
    for response, status_code in zip(responses, expected, strict=True):
        assert response.status_code == status_code
        assert str(tmp_path) not in response.text
        assert _SECRET not in response.text
        assert "Traceback" not in response.text
        assert "RuntimeError" not in response.text


def test_route_factory_returns_exactly_the_two_paths() -> None:
    routes = routes_chat_questions.chat_question_routes()
    paths = [getattr(route, "path", None) for route in routes]
    assert paths == [
        "/api/chat/questions",
        "/api/chat/questions/answer",
    ]
    assert routes_chat_questions.routes() is not None
