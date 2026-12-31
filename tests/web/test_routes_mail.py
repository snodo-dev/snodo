"""Tests for the read-only dashboard mail API."""

import threading

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.testclient import TestClient

from snodo.infrastructure.orchestrator_mailbox import read_messages, send_message
from snodo.infrastructure.orchestrator_registry import register_orchestrator
from snodo.web import routes_mail
from snodo.web.app import create_app
from snodo.web.mail import NOTICE
from snodo.web.projects import Project


def test_mail_route_is_read_only(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    a, b = tmp_path / "alpha", tmp_path / "beta"
    alice = register_orchestrator(a, "Alice")
    bob = register_orchestrator(b, "Bob")
    first = send_message(b, "first", sender=alice)
    reply = send_message(a, "reply", sender=bob, context_id=first["contextId"],
                         in_reply_to=first["messageId"])
    before = {p: p.read_bytes() for p in home.rglob("*.json")}
    client = TestClient(create_app([Project("alpha", a), Project("beta", b)]),
                        base_url="http://localhost")

    for _ in range(2):
        response = client.get("/api/mail")
        assert response.status_code == 200
        data = response.json()
        assert set(data) == {"notice", "orchestrators", "threads"}
        assert data["notice"] == NOTICE
        assert {item["name"] for item in data["orchestrators"]} == {"Alice", "Bob"}
        thread = data["threads"][0]
        assert thread["context_id"] == first["contextId"]
        assert {m["message_id"] for m in thread["messages"]} == {first["messageId"], reply["messageId"]}
        assert thread["unread"] == 2
        assert all(not m["read"] for m in thread["messages"])
    assert client.head("/api/mail").status_code == 200
    assert client.head("/api/mail").content == b""
    assert client.post("/api/mail").status_code == 405
    assert all(not m["metadata"].get("readAt") for p in (a, b)
               for m in read_messages(p, include_read=True, mark_read=False))
    assert before == {p: p.read_bytes() for p in home.rglob("*.json")}


def test_mail_fallback_and_worker_thread(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    app = create_app([])
    loop_thread = []
    worker_thread = []

    async def capture_thread(request, call_next):
        loop_thread.append(threading.get_ident())
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=capture_thread)

    def broken(projects):
        assert projects == []
        worker_thread.append(threading.get_ident())
        raise RuntimeError("unavailable")

    monkeypatch.setattr(routes_mail, "build_mail", broken)
    response = TestClient(app, base_url="http://localhost").get("/api/mail")
    assert response.status_code == 200
    assert response.json() == {"notice": NOTICE, "orchestrators": [], "threads": []}
    assert worker_thread and loop_thread and worker_thread[0] != loop_thread[0]
def test_mail_project_filter_keeps_involved_threads_and_their_messages(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    alpha, beta = tmp_path / "alpha", tmp_path / "beta"
    gamma, delta = tmp_path / "gamma", tmp_path / "delta"
    alice = register_orchestrator(alpha, "Alice")
    bob = register_orchestrator(beta, "Bob")
    carol = register_orchestrator(gamma, "Carol")
    dave = register_orchestrator(delta, "Dave")
    first = send_message(beta, "from alpha", sender=alice)
    reply = send_message(alpha, "from beta", sender=bob, context_id=first["contextId"],
                         in_reply_to=first["messageId"])
    unrelated = send_message(delta, "elsewhere", sender=carol)
    send_message(gamma, "elsewhere reply", sender=dave,
                 context_id=unrelated["contextId"], in_reply_to=unrelated["messageId"])
    projects = [
        Project("alpha", alpha), Project("beta", beta),
        Project("gamma", gamma), Project("delta", delta),
    ]
    client = TestClient(create_app(projects), base_url="http://localhost")

    chosen = client.get("/api/mail", params={"project": "alpha"})
    assert chosen.status_code == 200
    data = chosen.json()
    assert [thread["context_id"] for thread in data["threads"]] == [first["contextId"]]
    assert {m["message_id"] for m in data["threads"][0]["messages"]} == {
        first["messageId"], reply["messageId"],
    }
    assert {item["name"] for item in data["orchestrators"]} == {"Alice", "Bob"}

    everything = client.get("/api/mail")
    assert everything.status_code == 200
    assert {thread["context_id"] for thread in everything.json()["threads"]} == {
        first["contextId"], unrelated["contextId"],
    }
    assert {item["name"] for item in everything.json()["orchestrators"]} == {
        "Alice", "Bob", "Carol", "Dave",
    }

    unknown = client.get("/api/mail", params={"project": "missing"})
    assert unknown.status_code == 404
    assert unknown.json()["error"]
