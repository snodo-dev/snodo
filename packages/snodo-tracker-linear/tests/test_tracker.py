from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest

from snodo.trackers import TrackerError, TrackerItem, TrackerReference
from snodo_tracker_linear.client import LinearError
from snodo_tracker_linear.tracker import LinearTracker


class FakeClient:
    def __init__(self, *_args, **_kwargs):
        self.issues: dict[str, dict[str, Any]] = {}
        self.labels: dict[str, str] = {}
        self.label_names: dict[str, str] = {}
        self.created: list[dict[str, Any]] = []
        self.updates: list[tuple[str, dict[str, Any]]] = []
        self.attachments: list[tuple[str, str, str]] = []
        self.find_calls: list[str] = []
        self.team_lookups = 0
        self.refused = False
        self.closed = False
        self.states = [
            {"id": "state-todo", "name": "Todo", "type": "unstarted"},
            {"id": "state-progress", "name": "In Progress", "type": "started"},
            {"id": "state-done", "name": "Done", "type": "completed"},
        ]

    def find_team(self, key):
        self.team_lookups += 1
        assert key == "ENG"
        return {"id": "team-1", "states": deepcopy(self.states)}

    def find_issue_by_label(self, label):
        self.find_calls.append(label)
        for issue in self.issues.values():
            if label in issue["labels"]:
                return {
                    "id": issue["id"],
                    "identifier": issue["identifier"],
                    "url": issue["url"],
                }
        return None

    def ensure_label(self, team_id, name):
        assert team_id == "team-1"
        if name in self.labels:
            return self.labels[name]
        label_id = f"label-{len(self.labels) + 1}"
        self.labels[name] = label_id
        self.label_names[label_id] = name
        return label_id

    def create_issue(
        self,
        team_id,
        title,
        description,
        parent_id=None,
        label_ids=(),
        state_id=None,
    ):
        record = {
            "team_id": team_id,
            "title": title,
            "description": description,
            "parent_id": parent_id,
            "label_ids": list(label_ids),
            "state_id": state_id,
        }
        self.created.append(record)
        issue_id = f"issue-{len(self.issues) + 1}"
        issue = {
            "id": issue_id,
            "identifier": f"ENG-{len(self.issues) + 1}",
            "url": f"https://linear.app/eng/issue/{issue_id}",
            "title": title,
            "description": description,
            "state_id": state_id,
            "labels": {self.label_names[label_id] for label_id in label_ids},
        }
        self.issues[issue_id] = issue
        return {
            "id": issue_id,
            "identifier": issue["identifier"],
            "url": issue["url"],
        }

    def update_issue(self, issue_id, title=None, description=None, state_id=None):
        if self.refused:
            raise LinearError("Linear update issue failed")
        fields: dict[str, Any] = {}
        if title is not None:
            fields["title"] = title
        if description is not None:
            fields["description"] = description
        if state_id is not None:
            fields["state_id"] = state_id
        self.updates.append((issue_id, fields))
        issue = self.issues[issue_id]
        issue.update(fields)
        return None

    def read_issue(self, issue_id):
        issue = self.issues.get(issue_id)
        if issue is None:
            raise LinearError("Linear read issue: issue not found")
        state = next(
            (s for s in self.states if s["id"] == issue["state_id"]),
            {"id": "", "name": ""},
        )
        return {
            "title": issue["title"],
            "description": issue["description"],
            "url": issue["url"],
            "state": {"id": state["id"], "name": state["name"]},
        }

    def add_attachment(self, issue_id, url, title):
        self.attachments.append((issue_id, url, title))
        return None

    def close(self):
        self.closed = True

    def seed_issue(self, issue_id, title, labels, description=""):
        self.issues[issue_id] = {
            "id": issue_id,
            "identifier": f"ENG-{issue_id}",
            "url": f"https://linear.app/eng/issue/{issue_id}",
            "title": title,
            "description": description,
            "state_id": "state-todo",
            "labels": set(labels),
        }


def make_tracker(monkeypatch, **extra):
    monkeypatch.setenv("LINEAR_API_KEY", "test-token")
    client = FakeClient()
    monkeypatch.setattr(
        "snodo_tracker_linear.tracker.LinearClient", lambda *args, **kwargs: client
    )
    config = {
        "team_key": "ENG",
        "tracker": "linear",
        "tracker_identity": "tests",
        "title_formats": {
            "plan": "Plan: {title}",
            "wave": "Wave: {title}",
            "task": "{reference} — {title}",
        },
        "status_mapping": {
            "pending": "Todo",
            "in_progress": "In Progress",
            "completed": "Done",
            "blocked": "Nowhere",
        },
    }
    config.update(extra)
    return LinearTracker(".", config), client


def test_operations_and_lazy_client_credentials(monkeypatch):
    monkeypatch.delenv("LINEAR_API_KEY", raising=False)
    tracker = LinearTracker(".", {"team_key": "ENG", "tracker": "linear"})
    assert tracker.operations == frozenset({"sync"})
    assert tracker._client is None
    with pytest.raises(TrackerError, match="LINEAR_API_KEY"):
        tracker.find_item(TrackerReference("plan", "demo"))
    assert tracker._client is None

    monkeypatch.setenv("LINEAR_API_KEY", "test-token")
    client = FakeClient()
    calls = []

    def factory(*args, **kwargs):
        calls.append((args, kwargs))
        return client

    monkeypatch.setattr("snodo_tracker_linear.tracker.LinearClient", factory)
    assert tracker.find_item(TrackerReference("plan", "demo")) is None
    assert calls == [(("test-token", "api_key"), {})]
    tracker.close()
    assert client.closed is True
    assert tracker._client is None
    tracker.close()


def test_find_item_hit_and_miss(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("plan", "demo")
    label = tracker._reference_label(ref)
    assert label.startswith("snodo-ref-") and len(label) == len("snodo-ref-") + 64

    assert tracker.find_item(ref) is None
    assert client.find_calls == [label]

    client.seed_issue("issue-1", "Plan: Demo", [label])
    found = tracker.find_item(ref)
    assert found == TrackerItem("issue-1", "https://linear.app/eng/issue/issue-1")
    calls = len(client.find_calls)
    assert tracker.find_item(ref) == found
    assert len(client.find_calls) == calls

    other = TrackerReference("plan", "other")
    assert tracker.find_item(other) is None
    assert len(client.find_calls) == calls + 1


def test_ensure_plan_wave_task_parent_chain_and_idempotence(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    plan = tracker.ensure_item(
        TrackerReference("plan", "demo"), "Demo", None, "pending"
    )
    assert plan == TrackerItem("issue-1", "https://linear.app/eng/issue/issue-1")
    assert client.created[0] == {
        "team_id": "team-1",
        "title": "Plan: Demo",
        "description": "",
        "parent_id": None,
        "label_ids": ["label-1"],
        "state_id": "state-todo",
    }
    plan_label = tracker._reference_label(TrackerReference("plan", "demo"))
    assert client.label_names["label-1"] == plan_label

    wave = tracker.ensure_item(
        TrackerReference("wave", "demo:1"),
        "Wave 1",
        TrackerReference("plan", "demo"),
        "in_progress",
    )
    assert client.created[1] == {
        "team_id": "team-1",
        "title": "Wave: Wave 1",
        "description": "",
        "parent_id": plan.key,
        "label_ids": ["label-2"],
        "state_id": "state-progress",
    }
    task = tracker.ensure_item(
        TrackerReference("task", "demo:one"),
        "Do work",
        TrackerReference("wave", "demo:1"),
        "completed",
    )
    assert client.created[2] == {
        "team_id": "team-1",
        "title": "demo:one — Do work",
        "description": "",
        "parent_id": wave.key,
        "label_ids": ["label-3"],
        "state_id": "state-done",
    }
    assert task.key == "issue-3"
    assert client.team_lookups == 1

    created = len(client.created)
    lookups = len(client.find_calls)
    assert (
        tracker.ensure_item(
            TrackerReference("task", "demo:one"),
            "Changed",
            TrackerReference("wave", "demo:1"),
            "pending",
        )
        == task
    )
    assert len(client.created) == created
    assert len(client.find_calls) == lookups
    assert client.team_lookups == 1


def test_ensure_missing_parent_raises_without_creating(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    with pytest.raises(TrackerError, match="parent"):
        tracker.ensure_item(
            TrackerReference("wave", "demo:1"),
            "Wave 1",
            TrackerReference("plan", "missing"),
            "pending",
        )
    assert client.created == []
    assert client.labels == {}


def test_status_mapping_unmapped_unknown_state_and_errors_swallowed(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    item = tracker.ensure_item(
        TrackerReference("plan", "demo"), "Demo", None, "pending"
    )
    client.updates.clear()

    tracker.set_status(item, "completed")
    assert client.updates == [(item.key, {"state_id": "state-done"})]
    client.updates.clear()

    tracker.set_status(item, "errored")
    assert client.updates == []

    tracker.set_status(item, "blocked")
    assert client.updates == []

    client.refused = True
    tracker.set_status(item, "completed")
    assert client.updates == []


def test_update_item_idempotent_changes_dry_run_and_absent_description(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("task", "demo:one")
    item = tracker.ensure_item(ref, "Work", None, "pending")
    client.updates.clear()

    assert tracker.update_item(item, ref, "Work", "Existing") is True
    assert client.updates == [(item.key, {"description": "Existing"})]
    assert tracker.update_item(item, ref, "Work", "Existing") is False
    assert len(client.updates) == 1

    assert tracker.update_item(item, ref, "Revised", "Existing") is True
    assert client.updates[-1] == (
        item.key,
        {"title": "demo:one — Revised"},
    )
    assert tracker.update_item(item, ref, "Revised", "Existing") is False

    assert tracker.update_item(item, ref, "Revised", "New content") is True
    assert client.updates[-1] == (item.key, {"description": "New content"})
    assert tracker.update_item(item, ref, "Revised", "New content") is False

    writes = len(client.updates)
    assert tracker.update_item(item, ref, "Changed", "Other", dry_run=True) is True
    assert len(client.updates) == writes
    assert (
        tracker.update_item(item, ref, "Revised", "New content", dry_run=True) is False
    )

    assert tracker.update_item(item, ref, "Final", None) is True
    assert client.updates[-1] == (
        item.key,
        {"title": "demo:one — Final"},
    )
    assert client.issues[item.key]["description"] == "New content"
    assert tracker.update_item(item, ref, "Final", None) is False
    assert tracker.update_item(item, ref, "Final", "New content", dry_run=True) is False


def test_update_dry_run_does_not_write_then_second_call_returns_false(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("plan", "demo")
    item = tracker.ensure_item(ref, "Demo", None, "pending")
    client.updates.clear()

    assert tracker.update_item(item, ref, "Changed", "Body", dry_run=True) is True
    assert client.updates == []
    assert client.issues[item.key]["title"] == "Plan: Demo"
    assert client.issues[item.key]["description"] == ""

    assert tracker.update_item(item, ref, "Changed", "Body") is True
    assert client.updates == [
        (item.key, {"title": "Plan: Changed", "description": "Body"})
    ]
    assert tracker.update_item(item, ref, "Changed", "Body") is False
    assert tracker.update_item(item, ref, "Changed", "Body") is False


def test_github_attachment_only_for_qualifying_wave_or_task(monkeypatch):
    tracker, client = make_tracker(monkeypatch)

    issue_url = "https://github.com/acme/project/issues/12"
    wave_ref = TrackerReference("wave", issue_url)
    wave = tracker.ensure_item(wave_ref, "Wave", None, "pending")
    tracker.ensure_item(wave_ref, "Wave", None, "pending")
    assert client.attachments == [(wave.key, issue_url, "GitHub issue or pull request")]

    pull_url = "https://github.com/acme/project/pull/7"
    task = tracker.ensure_item(
        TrackerReference("task", pull_url), "Task", None, "pending"
    )
    assert client.attachments[-1] == (
        task.key,
        pull_url,
        "GitHub issue or pull request",
    )

    tracker.ensure_item(TrackerReference("task", "demo:one"), "Task", None, "pending")
    tracker.ensure_item(TrackerReference("plan", issue_url), "Plan", None, "pending")
    tracker.ensure_item(
        TrackerReference("task", "https://github.com.evil.test/acme/project/issues/1"),
        "Task",
        None,
        "pending",
    )
    tracker.ensure_item(
        TrackerReference("task", "http://github.com/acme/project/issues/2"),
        "Task",
        None,
        "pending",
    )
    tracker.ensure_item(
        TrackerReference("wave", "https://github.com/acme/project/issues/0"),
        "Wave",
        None,
        "pending",
    )
    assert len(client.attachments) == 2


def test_title_limit_shared_by_create_and_update(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("plan", "demo")
    title = "x" * 300
    item = tracker.ensure_item(ref, title, None, "pending")
    assert client.created[0]["title"] == ("Plan: " + title)[:255]
    assert tracker.update_item(item, ref, title, None) is False

    changed = "y" * 300
    assert tracker.update_item(item, ref, changed, None) is True
    assert client.updates[-1] == (
        item.key,
        {"title": ("Plan: " + changed)[:255]},
    )
    assert tracker.update_item(item, ref, changed, None) is False
