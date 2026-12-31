"""Origin links are local, read-only projections of the intent and mailbox."""

import json

import pytest

from snodo.infrastructure.orchestrator_mailbox import send_message
from snodo.web.plan_links_upstream import upstream_links
from snodo.web.projects import Project


@pytest.fixture
def chain(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    receiver = tmp_path / "receiver"
    sender = tmp_path / "sender"
    plan_dir = receiver / ".snodo" / "plans" / "local"
    plan_dir.mkdir(parents=True)
    (sender / ".snodo" / "plans-archive" / "remote").mkdir(parents=True)
    message = send_message(receiver, "private text", sender={"project": str(sender), "id": "orch-1"},
                           plan={"plan": "remote", "task": "task-1"})
    intent_dir = receiver / ".snodo" / "intents" / "int_abcdef"
    intent_dir.mkdir(parents=True)
    intent = {"id": "int_abcdef", "text": "intent", "from_message": {
        "message_id": message["messageId"], "from_project": str(sender), "from_orchestrator": "orch-1"}}
    (intent_dir / "intent.json").write_text(json.dumps(intent))
    (plan_dir / "plan.yml").write_text("intent_ref: int_abcdef\n")
    projects = [Project("receiver", receiver), Project("sender", sender)]
    return receiver, sender, home, message, intent_dir, projects


def test_complete_chain_is_read_only(chain):
    receiver, _, home, message, _, projects = chain
    mailbox = next((home / "mailbox").glob("*.json"))
    before = mailbox.read_bytes()
    assert upstream_links(projects, receiver, "local") == [{
        "message_id": message["messageId"], "sent_at": message["metadata"]["sentAt"],
        "from_project": "sender", "from_orchestrator": "orch-1", "plan": "remote",
        "task": "task-1", "linked_plan": {"project": "sender", "plan": "remote"},
    }]
    assert mailbox.read_bytes() == before


def test_unregistered_sender(chain):
    receiver, _, _, _, _, projects = chain
    result = upstream_links(projects[:1], receiver, "local")
    assert result[0]["from_project"] == "sender"
    assert result[0]["linked_plan"] is None


def test_missing_remote_plan(chain):
    receiver, sender, _, _, _, projects = chain
    (sender / ".snodo" / "plans-archive" / "remote").rmdir()
    assert upstream_links(projects, receiver, "local")[0]["linked_plan"] is None


def test_intent_without_message(chain):
    receiver, _, _, _, intent_dir, projects = chain
    path = intent_dir / "intent.json"
    intent = json.loads(path.read_text())
    del intent["from_message"]
    path.write_text(json.dumps(intent))
    assert upstream_links(projects, receiver, "local") == []


def test_unreadable_file(chain):
    receiver, _, home, _, _, projects = chain
    next((home / "mailbox").glob("*.json")).write_bytes(b"\xff")
    assert upstream_links(projects, receiver, "local") == []


@pytest.mark.parametrize("content", [None, "", "intent_ref: [broken\n"])
def test_missing_empty_or_broken_plan_file(chain, content):
    receiver, _, _, _, _, projects = chain
    path = receiver / ".snodo" / "plans" / "local" / "plan.yml"
    path.unlink()
    if content is not None:
        path.write_text(content)
    assert upstream_links(projects, receiver, "local") == []


def test_symlinked_plan_file_outside_is_refused(chain, tmp_path):
    receiver, _, _, _, _, projects = chain
    outside = tmp_path / "outside-plan.yml"
    outside.write_text("intent_ref: int_abcdef\n")
    path = receiver / ".snodo" / "plans" / "local" / "plan.yml"
    path.unlink()
    path.symlink_to(outside)
    assert upstream_links(projects, receiver, "local") == []


@pytest.mark.parametrize("name", ["../local", "/local", "..", "missing"])
def test_unsafe_or_missing_plan(chain, name):
    receiver, _, _, _, _, projects = chain
    assert upstream_links(projects, receiver, name) == []


def test_message_without_plan_reference(chain):
    receiver, _, home, _, _, projects = chain
    mailbox = next((home / "mailbox").glob("*.json"))
    data = json.loads(mailbox.read_text())
    del data["messages"][0]["metadata"]["plan"]
    mailbox.write_text(json.dumps(data))
    result = upstream_links(projects, receiver, "local")[0]
    assert (result["plan"], result["task"], result["linked_plan"]) == (None, None, None)
