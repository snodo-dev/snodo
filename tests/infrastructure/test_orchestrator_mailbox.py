"""Persistence and delivery semantics of the orchestrator mailbox."""

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

from snodo.infrastructure.orchestrator_mailbox import (
    MailboxError,
    get_message,
    read_messages,
    send_message,
)


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))


def test_shape_and_delivery(tmp_path):
    project = tmp_path / "project"
    now = datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)
    sender = {"id": "id", "name": "Name", "project": "/other"}
    message = send_message(
        project, " hello ", sender, "msg_parent", "ctx_existing", now=now
    )
    assert re.fullmatch(r"msg_[0-9a-f]{12}", message["messageId"])
    assert message == {
        "messageId": message["messageId"],
        "contextId": "ctx_existing",
        "role": "ROLE_AGENT",
        "parts": [{"text": "hello"}],
        "metadata": {
            "from": sender,
            "toProject": str(project.resolve()),
            "sentAt": "2026-01-02T03:04:00Z",
            "readAt": None,
            "inReplyTo": "msg_parent",
        },
    }
    directory = tmp_path / "home" / "mailbox"
    name = hashlib.sha256(str(project.resolve()).encode()).hexdigest()[:16] + ".json"
    assert json.loads((directory / name).read_text()) == {
        "project": str(project.resolve()),
        "messages": [message],
    }
    assert directory.stat().st_mode & 0o777 == 0o700
    assert read_messages(project, mark_read=False) == [message]
    delivered = read_messages(project, now=now)
    assert delivered[0]["metadata"]["readAt"] == "2026-01-02T03:04:00Z"
    assert read_messages(project) == []
    assert read_messages(project, include_read=True) == delivered
    assert get_message(project, message["messageId"]) == delivered[0]
    assert get_message(project, "missing") is None


def test_order_limit_and_isolation(tmp_path):
    project = tmp_path / "one"
    messages = [send_message(project, str(i)) for i in range(3)]
    assert re.fullmatch(r"ctx_[0-9a-f]{12}", messages[0]["contextId"])
    assert read_messages(project, limit=2, mark_read=False) == messages[:2]
    assert read_messages(project, limit=0) == []
    assert len(read_messages(project, limit=2)) == 2
    assert read_messages(project, mark_read=False) == messages[2:]
    assert read_messages(tmp_path / "two") == []
    assert get_message(tmp_path / "two", messages[0]["messageId"]) is None
    send_message(tmp_path / "two", "separate")
    assert len(read_messages(project, include_read=True)) == 3


@pytest.mark.parametrize("text", ["   ", "x" * 16385])
def test_invalid_text_does_not_leak(tmp_path, text):
    with pytest.raises(MailboxError) as exc:
        send_message(tmp_path, text)
    assert text not in str(exc.value)


def test_full_mailbox_evicts_oldest_read_only(tmp_path):
    messages = [send_message(tmp_path, f"message {i}") for i in range(200)]
    with pytest.raises(MailboxError, match="full") as exc:
        send_message(tmp_path, "private new text")
    assert "private new text" not in str(exc.value)
    assert len(read_messages(tmp_path, limit=2)) == 2
    newest = send_message(tmp_path, "new")
    stored = read_messages(tmp_path, include_read=True, limit=200, mark_read=False)
    assert len(stored) == 200
    assert stored[0]["messageId"] == messages[1]["messageId"]
    assert stored[-1] == newest
    assert get_message(tmp_path, messages[0]["messageId"]) is None


def test_concurrent_sends(tmp_path):
    with ThreadPoolExecutor(max_workers=2) as pool:
        messages = list(pool.map(lambda text: send_message(tmp_path, text), ["a", "b"]))
    stored = read_messages(tmp_path, mark_read=False)
    assert {m["messageId"] for m in stored} == {m["messageId"] for m in messages}
