"""Read-only downstream plan links across project mailboxes."""

import json
from datetime import datetime, timedelta, timezone

from snodo.infrastructure.intent_store import IntentStore
from snodo.infrastructure.orchestrator_mailbox import _location, send_message
from snodo.web.plan_links_downstream import downstream_links
from snodo.web.projects import Project


def test_links_and_isolated_failures(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    source, dest, bad, broken = (tmp_path / name for name in ("source", "dest", "bad", "broken"))
    projects = [Project(p.name, p) for p in (source, bad, dest, broken)]
    sender = {"project": str(source)}
    first = send_message(dest, "private text", sender, plan={"plan": "release", "task": "ship"})
    second = send_message(dest, "other", sender, plan={"plan": "release", "task": None})
    send_message(dest, "wrong plan", sender, plan={"plan": "different"})
    send_message(dest, "wrong sender", {"project": str(bad)}, plan={"plan": "release"})
    send_message(bad, "corrupt", sender, plan={"plan": "release"})
    _, directory, filename = _location(bad)
    (directory / filename).write_text("{broken")
    third = send_message(broken, "no intents", sender, plan={"plan": "release"})
    intent_dir = broken / ".snodo" / "intents" / "int_abcdef"
    intent_dir.mkdir(parents=True)
    (intent_dir / "intent.json").write_text("{")

    class Audit:
        def append_event(self, *args):
            pass

    intent = IntentStore(dest, audit_log=Audit()).record(
        "intent", from_message={"message_id": first["messageId"], "from_project": str(source),
                                "from_orchestrator": "agent"})
    for folder in ("plans", "plans-archive"):
        plan = dest / ".snodo" / folder / folder
        plan.mkdir(parents=True)
        (plan / "plan.yml").write_text(f"name: {folder}\nintent_ref: {intent['id']}\n")
    _, directory, filename = _location(dest)
    before = (directory / filename).read_bytes()
    links = downstream_links(projects, source, "release")
    assert [entry["message_id"] for entry in links] == [first["messageId"], second["messageId"], third["messageId"]]
    assert links[0] == {"message_id": first["messageId"], "sent_at": first["metadata"]["sentAt"],
                        "to_project": "dest", "task": "ship", "plans": [{"project": "dest", "plan": "plans"}]}
    assert links[1]["task"] is None and links[1]["plans"] == []
    assert links[2]["plans"] == []
    assert (directory / filename).read_bytes() == before
    assert downstream_links(projects, source, "../release") == []
    assert "private text" not in json.dumps(links)


def test_cap_and_order(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    source, dest = tmp_path / "source", tmp_path / "dest"
    now = datetime(2025, 1, 1, tzinfo=timezone.utc)
    messages = [send_message(dest, "text", {"project": str(source)}, now=now + timedelta(seconds=i),
                             plan={"plan": "p"}) for i in reversed(range(55))]
    links = downstream_links([Project("dest", dest)], source, "p")
    assert len(links) == 50
    assert [entry["message_id"] for entry in links] == [m["messageId"] for m in reversed(messages)][0:50]
