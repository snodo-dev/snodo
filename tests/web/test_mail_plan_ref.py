"""Mail projections include optional plan references without modifying mailboxes."""

import json
from types import SimpleNamespace

import pytest

from snodo.infrastructure.orchestrator_mailbox import send_message
from snodo.web.mail import build_mail


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ({"plan": "release", "task": "review"}, ("release", "review")),
        ({"plan": "release", "task": None}, ("release", None)),
        ({"plan": "release"}, ("release", None)),
        (None, (None, None)),
        ("invalid", (None, None)),
        ({"plan": 42, "task": "review"}, (None, None)),
        ({"task": "review"}, (None, None)),
    ],
)
def test_mail_plan_reference(tmp_path, monkeypatch, reference, expected):
    home = tmp_path / "home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    project = tmp_path / "project"
    sent = send_message(project, "hello")
    mailbox = next((home / "mailbox").glob("*.json"))
    data = json.loads(mailbox.read_text())
    if reference is not None:
        data["messages"][0]["metadata"]["plan"] = reference
    mailbox.write_text(json.dumps(data))
    before = mailbox.read_bytes()

    threads = build_mail([SimpleNamespace(path=project, name="project")])["threads"]
    message = threads[0]["messages"][0]
    assert (message["plan"], message["task"]) == expected
    assert message["message_id"] == sent["messageId"]
    assert message["text"] == "hello"
    assert mailbox.read_bytes() == before
