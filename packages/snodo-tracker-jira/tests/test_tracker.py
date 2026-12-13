from __future__ import annotations

from snodo.trackers import TrackerItem, TrackerReference
from snodo_tracker_jira.tracker import JiraTracker


class FakeClient:
    def __init__(self, *_args):
        self.issues = {}
        self.created = []
        self.moves = []
        self.links = []
        self.refused = False
        self.foreign = []
        self.search_count = 0
        self.hide_search_hits = False

    def find_issues_by_label(self, project, label):
        assert project == "ABC"
        self.search_count += 1
        if self.hide_search_hits:
            return []
        return [issue for issue in self.issues.values() if label in issue["labels"] and "snodo" in issue["labels"]] + [
            issue for issue in self.foreign if label in issue["labels"] and "snodo" in issue["labels"]
        ]

    def read_issue(self, key):
        issue = self.issues.get(key)
        if issue is None:
            # Foreign search hits must not be trusted as our items.
            return {"key": key, "url": "https://jira.example/browse/" + key, "labels": []}
        return {"key": key, "url": "https://jira.example/browse/" + key}

    def create_issue(self, project, issue_type, summary, parent, labels, fields):
        self.created.append((project, issue_type, summary, parent, labels, fields))
        key = f"ABC-{len(self.created)}"
        self.issues[key] = {"key": key, "labels": labels}
        return key

    def move_issue(self, key, status):
        self.moves.append((key, status))
        if self.refused:
            raise RuntimeError("transition refused")
        return True

    def add_remote_link(self, key, url, title):
        self.links.append((key, url, title))

    def close(self):
        pass


def make_tracker(monkeypatch, **extra):
    monkeypatch.setenv("JIRA_API_TOKEN", "test-token")
    client = FakeClient()
    monkeypatch.setattr("snodo_tracker_jira.tracker.JiraClient", lambda *args: client)
    config = {
        "site": "https://jira.example", "project_key": "ABC", "flavor": "datacenter",
        "token": "env:JIRA_API_TOKEN", "labels": ["team"], "fields": {"priority": {"id": "2"}},
        "title_formats": {"plan": "Plan: {title}", "wave": "Wave: {title}", "task": "{reference} — {title}"},
        "status_mapping": {"completed": "Done"},
    }
    config.update(extra)
    return JiraTracker(".", config), client


def test_create_and_idempotent_sync(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("plan", "demo")
    created = tracker.ensure_item(ref, "Demo", None, "pending")
    second = tracker.ensure_item(ref, "Demo", None, "pending")
    assert created == second
    assert len(client.created) == 1
    project, issue_type, title, parent, labels, fields = client.created[0]
    assert (project, issue_type, title, parent) == ("ABC", "Epic", "Plan: Demo", None)
    assert "snodo" in labels and any(label.startswith("snodo-ref-") for label in labels)
    assert "team" in labels and fields == {"priority": {"id": "2"}}


def test_parent_type_and_title_format(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    plan = tracker.ensure_item(TrackerReference("plan", "demo"), "Demo", None, "pending")
    wave = tracker.ensure_item(TrackerReference("wave", "demo:1"), "Wave 1", TrackerReference("plan", "demo"), "pending")
    assert client.created[1][1:4] == ("Task", "Wave: Wave 1", plan.key)
    task = tracker.ensure_item(TrackerReference("task", "demo:one"), "Do work", TrackerReference("wave", "demo:1"), "pending")
    assert client.created[2][1:4] == ("Sub-task", "demo:one — Do work", wave.key)
    assert task.key == "ABC-3"


def test_find_by_reference_label_and_ignore_foreign(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("task", "p:t")
    label = tracker._reference_label(ref)
    client.foreign.append({"key": "ABC-99", "labels": [label]})
    # A reference hit without the explicit Snodo marker is not ours.
    assert tracker.find_item(ref) is None
    item = tracker.ensure_item(ref, "Task", None, "pending")
    assert item.key == "ABC-1"
    assert tracker.find_item(ref) == item
    assert len(client.created) == 1


def test_status_mapping_unmapped_and_refused_transition(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    item = TrackerItem("ABC-1", "https://jira.example/browse/ABC-1")
    tracker.set_status(item, "pending")
    assert client.moves == []
    client.refused = True
    tracker.set_status(item, "completed")
    assert client.moves == [("ABC-1", "Done")]


def test_github_remote_link_once_and_reject_untrusted_url(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    valid = "https://github.com/acme/project/issues/12"
    ref = TrackerReference("wave", valid)
    tracker.ensure_item(ref, "Wave", None, "pending")
    tracker.ensure_item(ref, "Wave", None, "pending")
    assert len(client.links) == 1
    assert client.links[0][1] == valid

    phishing = TrackerReference("task", "https://github.com.evil.test/acme/project/issues/1")
    tracker.ensure_item(phishing, "Task", None, "pending")
    assert len(client.links) == 1


def test_created_item_is_found_from_same_tracker_memory(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("plan", "just-created")
    item = tracker.ensure_item(ref, "Plan", None, "pending")
    client.hide_search_hits = True
    searches = client.search_count
    assert tracker.find_item(ref) == item
    assert client.search_count == searches


def test_separate_tracker_finds_created_item_through_search(monkeypatch):
    tracker, client = make_tracker(monkeypatch)
    ref = TrackerReference("plan", "shared-search")
    item = tracker.ensure_item(ref, "Plan", None, "pending")
    config = {
        "site": "https://jira.example", "project_key": "ABC", "flavor": "datacenter",
        "token": "env:JIRA_API_TOKEN", "labels": ["team"], "status_mapping": {},
    }
    second_tracker = JiraTracker(".", config)
    second_tracker._client = client
    searches = client.search_count
    assert second_tracker.find_item(ref) == item
    assert client.search_count == searches + 1
