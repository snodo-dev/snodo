"""The dashboard mail projection never changes its underlying stores."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from snodo.infrastructure.orchestrator_mailbox import read_messages, send_message
from snodo.infrastructure.orchestrator_registry import register_orchestrator
from snodo.web.mail import NOTICE, build_mail


def test_mail_threads_and_read_only(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    now = datetime.now(timezone.utc)
    a, b = tmp_path / "alpha", tmp_path / "beta"
    alice = register_orchestrator(a, "Alice", now=now - timedelta(minutes=1))
    bob = register_orchestrator(b, "Bob", now=now)
    original = send_message(b, "first", sender=alice, now=now - timedelta(seconds=2))
    reply = send_message(a, "reply", sender=bob, context_id=original["contextId"],
                         in_reply_to=original["messageId"], now=now - timedelta(seconds=1))
    other = send_message(b, "other", sender=alice, now=now)
    read_messages(a, mark_read=True)
    before = {p: p.read_bytes() for p in home.rglob("*.json")}
    projects = [SimpleNamespace(path=a, name="alpha"), SimpleNamespace(path=b, name="beta")]
    data = build_mail(projects)
    again = build_mail(projects)
    assert data["notice"] == NOTICE
    assert [o["name"] for o in data["orchestrators"]] == ["Bob", "Alice"]
    assert all("project" in o for o in data["orchestrators"])
    assert [t["context_id"] for t in data["threads"]] == [other["contextId"], original["contextId"]]
    thread = data["threads"][1]
    assert thread["participants"] == ["Alice", "Bob"]
    assert thread["unread"] == 1
    assert [m["message_id"] for m in thread["messages"]] == [original["messageId"], reply["messageId"]]
    assert thread["messages"][1]["in_reply_to"] == original["messageId"]
    assert thread["messages"][0]["from"]["project_name"] == "alpha"
    assert thread["messages"][0]["to_project_name"] == "beta"
    assert [t["unread"] for t in again["threads"]] == [1, 1]
    assert before == {p: p.read_bytes() for p in home.rglob("*.json")}


def test_missing_and_corrupt_mailboxes(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    project = SimpleNamespace(path=tmp_path / "missing", name="missing")
    assert build_mail([project]) == {"notice": NOTICE, "orchestrators": [], "threads": []}
    assert not home.exists()
    send_message(project.path, "hello")
    mailbox = next((home / "mailbox").glob("*.json"))
    mailbox.write_text("{broken", encoding="utf-8")
    assert build_mail([project])["threads"] == []
    assert mailbox.read_text(encoding="utf-8") == "{broken"


def test_text_parts_and_distinct_project_paths(tmp_path, monkeypatch):
    import json

    home = tmp_path / "home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    project = tmp_path / "project"
    sent = send_message(project, "hello")
    mailbox = next((home / "mailbox").glob("*.json"))
    data = json.loads(mailbox.read_text())
    data["messages"][0]["parts"] = [{"text": " first "}, {"text": "second\n"}]
    mailbox.write_text(json.dumps(data))
    dashboard = SimpleNamespace(path=project, name="project")
    threads = build_mail([dashboard, dashboard])["threads"]
    assert len(threads) == 1
    assert threads[0]["messages"][0]["message_id"] == sent["messageId"]
    assert threads[0]["messages"][0]["text"] == " first \nsecond\n"
