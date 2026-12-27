from __future__ import annotations

import json
import re
from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
from typing import Any

import httpx
import pytest

from snodo.trackers import Tracker, TrackerReference
from snodo.trackers.conformance import run_tracker_contract
from snodo.trackers.reconciler import reconcile_plan
from snodo_tracker_linear.client import LinearClient
from snodo_tracker_linear.tracker import LinearTracker

CREDENTIAL = "lin_fake_conformance_token"
TEAM_KEY = "ENG"
TEAM_ID = "team-eng"
_OPERATION = re.compile(r"\b(?:query|mutation)\s+(\w+)\s*\(")


class _FakeLinear:
    """In-memory Linear GraphQL service for the operations LinearClient uses."""

    def __init__(self) -> None:
        self.teams: dict[str, dict[str, Any]] = {
            TEAM_ID: {
                "id": TEAM_ID,
                "key": TEAM_KEY,
                "states": [
                    {"id": "state-backlog", "name": "Backlog", "type": "backlog"},
                    {"id": "state-todo", "name": "Todo", "type": "unstarted"},
                    {"id": "state-progress", "name": "In Progress", "type": "started"},
                    {"id": "state-done", "name": "Done", "type": "completed"},
                ],
            }
        }
        self.labels: dict[str, dict[str, Any]] = {}
        self.issues: dict[str, dict[str, Any]] = {}
        self.attachments: dict[str, dict[str, str]] = {}
        self.requests: list[httpx.Request] = []
        self.writes: list[tuple[str, str]] = []
        self.fail = False
        self._next_label = 1
        self._next_issue = 1
        self._next_attachment = 1

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method != "POST" or request.url.path != "/graphql":
            return self._errors("Expected POST /graphql")
        if request.headers.get("Authorization") != CREDENTIAL:
            return self._errors("Invalid Linear token")
        if request.headers.get("Content-Type") != "application/json":
            return self._errors("Content-Type must be application/json")
        if self.fail:
            return self._errors("simulated failure")
        try:
            body = json.loads(request.content)
        except ValueError:
            return self._errors("Request body must be JSON")
        if not isinstance(body, Mapping) or set(body) != {"query", "variables"}:
            return self._errors("GraphQL body must contain query and variables")
        query = body["query"]
        variables = body["variables"]
        if not isinstance(query, str) or not isinstance(variables, Mapping):
            return self._errors("query must be a string and variables an object")
        match = _OPERATION.search(query)
        if match is None:
            return self._errors("GraphQL document has no named operation")
        handlers = {
            "Teams": self._teams,
            "TeamStates": self._team_states,
            "IssuesByLabel": self._issues_by_label,
            "IssueLabels": self._issue_labels,
            "IssueLabelCreate": self._issue_label_create,
            "IssueCreate": self._issue_create,
            "IssueUpdate": self._issue_update,
            "Issue": self._read_issue,
            "AttachmentCreate": self._attachment_create,
        }
        handler = handlers.get(match.group(1))
        if handler is None:
            return self._errors(f"Unsupported operation {match.group(1)!r}")
        return handler(query, variables)

    @staticmethod
    def _errors(message: str) -> httpx.Response:
        return httpx.Response(200, json={"errors": [{"message": message}]})

    @staticmethod
    def _data(data: Mapping[str, Any]) -> httpx.Response:
        return httpx.Response(200, json={"data": data})

    @staticmethod
    def _shape_error(
        operation: str,
        query: str,
        variables: Mapping[str, Any],
        expected: set[str],
        fragments: tuple[str, ...],
    ) -> str | None:
        if set(variables) != expected:
            return (
                f"{operation}: expected variables {sorted(expected)}, "
                f"got {sorted(variables)}"
            )
        for fragment in fragments:
            if fragment not in query:
                return f"{operation}: query missing {fragment!r}"
        return None

    @staticmethod
    def _valid_page_size(value: Any) -> bool:
        return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 100

    @staticmethod
    def _valid_cursor(value: Any) -> bool:
        return value is None or isinstance(value, str)

    @staticmethod
    def _connection(nodes: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "nodes": deepcopy(nodes),
            "pageInfo": {"hasNextPage": False, "endCursor": None},
        }

    def _team_state(self, team_id: str, state_id: str) -> dict[str, Any] | None:
        for state in self.teams[team_id]["states"]:
            if state["id"] == state_id:
                return state
        return None

    def _teams(self, query: str, variables: Mapping[str, Any]) -> httpx.Response:
        bad = self._shape_error(
            "Teams",
            query,
            variables,
            {"first", "after"},
            (
                "teams(first: $first, after: $after)",
                "states(first: $first)",
                "nodes { id name type }",
                "pageInfo { hasNextPage endCursor }",
            ),
        )
        if bad:
            return self._errors(bad)
        if not self._valid_page_size(variables["first"]) or not self._valid_cursor(variables["after"]):
            return self._errors("Teams: invalid pagination variables")
        nodes = [
            {
                "id": team["id"],
                "key": team["key"],
                "states": self._connection(team["states"]),
            }
            for team in self.teams.values()
        ]
        return self._data({"teams": self._connection(nodes)})

    def _team_states(self, query: str, variables: Mapping[str, Any]) -> httpx.Response:
        bad = self._shape_error(
            "TeamStates",
            query,
            variables,
            {"id", "first", "after"},
            (
                "team(id: $id)",
                "states(first: $first, after: $after)",
                "nodes { id name type }",
                "pageInfo { hasNextPage endCursor }",
            ),
        )
        if bad:
            return self._errors(bad)
        team_id = variables["id"]
        if not isinstance(team_id, str) or team_id not in self.teams:
            return self._errors("TeamStates: team not found")
        if not self._valid_page_size(variables["first"]) or not self._valid_cursor(variables["after"]):
            return self._errors("TeamStates: invalid pagination variables")
        return self._data({
            "team": {
                "id": team_id,
                "states": self._connection(self.teams[team_id]["states"]),
            }
        })

    def _issues_by_label(self, query: str, variables: Mapping[str, Any]) -> httpx.Response:
        bad = self._shape_error(
            "IssuesByLabel",
            query,
            variables,
            {"label", "first", "after"},
            (
                "filter: { labels: { name: { eq: $label } } }",
                "first: $first",
                "after: $after",
                "nodes { id identifier url }",
                "pageInfo { hasNextPage endCursor }",
            ),
        )
        if bad:
            return self._errors(bad)
        label_name = variables["label"]
        if not isinstance(label_name, str):
            return self._errors("IssuesByLabel: label must be a string")
        if not self._valid_page_size(variables["first"]) or not self._valid_cursor(variables["after"]):
            return self._errors("IssuesByLabel: invalid pagination variables")
        label_ids = {
            label_id
            for label_id, label in self.labels.items()
            if label["name"] == label_name
        }
        nodes = [
            {
                "id": issue["id"],
                "identifier": issue["identifier"],
                "url": issue["url"],
            }
            for issue in self.issues.values()
            if label_ids.intersection(issue["labels"])
        ]
        return self._data({"issues": self._connection(nodes)})

    def _issue_labels(self, query: str, variables: Mapping[str, Any]) -> httpx.Response:
        bad = self._shape_error(
            "IssueLabels",
            query,
            variables,
            {"name", "first", "after"},
            (
                "issueLabels(",
                "filter: { name: { eq: $name } }",
                "first: $first",
                "after: $after",
                "nodes { id name }",
                "pageInfo { hasNextPage endCursor }",
            ),
        )
        if bad:
            return self._errors(bad)
        name = variables["name"]
        if not isinstance(name, str):
            return self._errors("IssueLabels: name must be a string")
        if not self._valid_page_size(variables["first"]) or not self._valid_cursor(variables["after"]):
            return self._errors("IssueLabels: invalid pagination variables")
        nodes = [
            {"id": label_id, "name": label["name"]}
            for label_id, label in self.labels.items()
            if label["name"] == name
        ]
        return self._data({"issueLabels": self._connection(nodes)})

    def _issue_label_create(self, query: str, variables: Mapping[str, Any]) -> httpx.Response:
        bad = self._shape_error(
            "IssueLabelCreate",
            query,
            variables,
            {"input"},
            (
                "issueLabelCreate(input: $input)",
                "success",
                "issueLabel { id }",
            ),
        )
        if bad:
            return self._errors(bad)
        payload = variables["input"]
        if not isinstance(payload, Mapping) or set(payload) != {"name", "color", "teamId"}:
            return self._errors("IssueLabelCreate: unexpected input shape")
        name = payload["name"]
        team_id = payload["teamId"]
        if (
            not isinstance(name, str)
            or not name
            or not isinstance(payload["color"], str)
            or not isinstance(team_id, str)
            or team_id not in self.teams
        ):
            return self._errors("IssueLabelCreate: invalid input")
        label_id = f"label-{self._next_label}"
        self._next_label += 1
        self.labels[label_id] = {
            "id": label_id,
            "name": name,
            "color": payload["color"],
            "team_id": team_id,
        }
        self.writes.append(("IssueLabelCreate", label_id))
        return self._data({
            "issueLabelCreate": {"success": True, "issueLabel": {"id": label_id}}
        })

    def _issue_create(self, query: str, variables: Mapping[str, Any]) -> httpx.Response:
        bad = self._shape_error(
            "IssueCreate",
            query,
            variables,
            {"input"},
            (
                "issueCreate(input: $input)",
                "success",
                "issue { id identifier url }",
            ),
        )
        if bad:
            return self._errors(bad)
        payload = variables["input"]
        allowed = {"teamId", "title", "description", "parentId", "labelIds", "stateId"}
        if (
            not isinstance(payload, Mapping)
            or not {"teamId", "title", "description"}.issubset(payload)
            or set(payload) - allowed
        ):
            return self._errors("IssueCreate: unexpected input shape")
        team_id = payload["teamId"]
        title = payload["title"]
        description = payload["description"]
        if (
            not isinstance(team_id, str)
            or team_id not in self.teams
            or not isinstance(title, str)
            or not title
            or not isinstance(description, str)
        ):
            return self._errors("IssueCreate: invalid required input")
        parent_id = payload.get("parentId")
        if parent_id is not None:
            parent = self.issues.get(parent_id) if isinstance(parent_id, str) else None
            if parent is None or parent["team_id"] != team_id:
                return self._errors("IssueCreate: parent does not exist in team")
        label_ids = payload.get("labelIds", [])
        if not isinstance(label_ids, list) or any(
            not isinstance(label_id, str)
            or label_id not in self.labels
            or self.labels[label_id]["team_id"] != team_id
            for label_id in label_ids
        ):
            return self._errors("IssueCreate: labels must belong to team")
        state_id = payload.get("stateId")
        if state_id is not None and (
            not isinstance(state_id, str) or self._team_state(team_id, state_id) is None
        ):
            return self._errors("IssueCreate: state does not belong to team")
        issue_id = f"issue-{self._next_issue}"
        identifier = f"{self.teams[team_id]['key']}-{self._next_issue}"
        self._next_issue += 1
        issue = {
            "id": issue_id,
            "identifier": identifier,
            "url": f"https://linear.app/{self.teams[team_id]['key'].lower()}/issue/{identifier}",
            "team_id": team_id,
            "title": title,
            "description": description,
            "parent_id": parent_id,
            "labels": list(label_ids),
            "state_id": state_id,
        }
        self.issues[issue_id] = issue
        self.writes.append(("IssueCreate", issue_id))
        return self._data({
            "issueCreate": {
                "success": True,
                "issue": {
                    "id": issue_id,
                    "identifier": identifier,
                    "url": issue["url"],
                },
            }
        })

    def _issue_update(self, query: str, variables: Mapping[str, Any]) -> httpx.Response:
        bad = self._shape_error(
            "IssueUpdate",
            query,
            variables,
            {"id", "input"},
            (
                "issueUpdate(id: $id, input: $input)",
                "success",
                "issue { id identifier url }",
            ),
        )
        if bad:
            return self._errors(bad)
        issue_id = variables["id"]
        payload = variables["input"]
        issue = self.issues.get(issue_id) if isinstance(issue_id, str) else None
        if issue is None:
            return self._errors("IssueUpdate: issue not found")
        allowed = {"title", "description", "stateId"}
        if not isinstance(payload, Mapping) or not payload or set(payload) - allowed:
            return self._errors("IssueUpdate: unexpected input shape")
        for field in ("title", "description"):
            if field in payload and not isinstance(payload[field], str):
                return self._errors(f"IssueUpdate: {field} must be a string")
        if "stateId" in payload and (
            not isinstance(payload["stateId"], str)
            or self._team_state(issue["team_id"], payload["stateId"]) is None
        ):
            return self._errors("IssueUpdate: state does not belong to team")
        if "title" in payload:
            issue["title"] = payload["title"]
        if "description" in payload:
            issue["description"] = payload["description"]
        if "stateId" in payload:
            issue["state_id"] = payload["stateId"]
        self.writes.append(("IssueUpdate", issue_id))
        return self._data({
            "issueUpdate": {
                "success": True,
                "issue": {
                    "id": issue["id"],
                    "identifier": issue["identifier"],
                    "url": issue["url"],
                },
            }
        })

    def _read_issue(self, query: str, variables: Mapping[str, Any]) -> httpx.Response:
        bad = self._shape_error(
            "Issue",
            query,
            variables,
            {"id"},
            (
                "issue(id: $id)",
                "title",
                "description",
                "url",
                "state { id name }",
            ),
        )
        if bad:
            return self._errors(bad)
        issue_id = variables["id"]
        issue = self.issues.get(issue_id) if isinstance(issue_id, str) else None
        if issue is None:
            return self._errors("Issue: issue not found")
        state = None
        if isinstance(issue["state_id"], str):
            state = self._team_state(issue["team_id"], issue["state_id"])
        state_payload = {
            "id": state["id"] if state else "",
            "name": state["name"] if state else "",
        }
        return self._data({
            "issue": {
                "title": issue["title"],
                "description": issue["description"],
                "url": issue["url"],
                "state": state_payload,
            }
        })

    def _attachment_create(self, query: str, variables: Mapping[str, Any]) -> httpx.Response:
        bad = self._shape_error(
            "AttachmentCreate",
            query,
            variables,
            {"input"},
            (
                "attachmentCreate(input: $input)",
                "success",
                "attachment { id }",
            ),
        )
        if bad:
            return self._errors(bad)
        payload = variables["input"]
        if not isinstance(payload, Mapping) or set(payload) != {"issueId", "title", "url"}:
            return self._errors("AttachmentCreate: unexpected input shape")
        issue_id = payload["issueId"]
        title = payload["title"]
        url = payload["url"]
        if (
            not isinstance(issue_id, str)
            or issue_id not in self.issues
            or not isinstance(title, str)
            or not title
            or not isinstance(url, str)
            or not url
        ):
            return self._errors("AttachmentCreate: invalid input")
        for attachment_id, attachment in self.attachments.items():
            if attachment["issueId"] == issue_id and attachment["url"] == url:
                return self._data({
                    "attachmentCreate": {
                        "success": True,
                        "attachment": {"id": attachment_id},
                    }
                })
        attachment_id = f"attachment-{self._next_attachment}"
        self._next_attachment += 1
        self.attachments[attachment_id] = {
            "issueId": issue_id,
            "title": title,
            "url": url,
        }
        self.writes.append(("AttachmentCreate", attachment_id))
        return self._data({
            "attachmentCreate": {
                "success": True,
                "attachment": {"id": attachment_id},
            }
        })


def _config(**overrides: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "team_key": TEAM_KEY,
        "token": "env:LINEAR_API_KEY",
        "tracker": "linear",
        "tracker_identity": "conformance",
        "status_mapping": {
            "pending": "Todo",
            "in_progress": "In Progress",
            "completed": "Done",
            "blocked": "Backlog",
            "errored": "Backlog",
            "unmerged": "Backlog",
        },
    }
    config.update(overrides)
    return config


def _install(monkeypatch: pytest.MonkeyPatch, fake: _FakeLinear) -> None:
    monkeypatch.setenv("LINEAR_API_KEY", CREDENTIAL)

    def client_factory(token: str, auth_kind: str) -> LinearClient:
        assert token == CREDENTIAL
        assert auth_kind == "api_key"
        return LinearClient(token, auth_kind, transport=httpx.MockTransport(fake))

    monkeypatch.setattr("snodo_tracker_linear.tracker.LinearClient", client_factory)


class _MemoryMappingStore:
    def __init__(self) -> None:
        self.entries: dict[tuple[str, str, str, str, str], dict[str, str]] = {}

    def get_entry(
        self, tracker: str, identity: str, plan: str, kind: str, item_id: str
    ) -> dict[str, str] | None:
        return self.entries.get((tracker, identity, plan, kind, item_id))

    def put_entry(
        self,
        tracker: str,
        identity: str,
        plan: str,
        kind: str,
        item_id: str,
        key: str,
        url: str,
        status: str,
    ) -> dict[str, str]:
        entry = {"key": key, "url": url, "status": status}
        self.entries[(tracker, identity, plan, kind, item_id)] = entry
        return entry


def _small_plan() -> dict[str, Any]:
    return {
        "name": "linear-sync",
        "intent": "Mirror the plan into Linear",
        "waves": [
            {
                "id": "1",
                "title": "Foundation",
                "description": "Build the contract checks",
                "tasks": [
                    {
                        "id": "1.1",
                        "title": "Write the client",
                        "description": "Call the Linear API",
                        "status": "pending",
                    },
                    {
                        "id": "1.2",
                        "title": "Add the tracker",
                        "description": "Mirror parent chains",
                        "status": "completed",
                    },
                ],
            }
        ],
    }


def test_linear_tracker_conforms(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeLinear()
    _install(monkeypatch, fake)
    trackers: list[LinearTracker] = []

    def factory(root: Path, config: Mapping[str, Any]) -> Tracker:
        tracker = LinearTracker(root, {**_config(), **config})
        trackers.append(tracker)
        return tracker

    def failure_probe(tracker: Tracker) -> None:
        fake.fail = True
        try:
            tracker.find_item(TrackerReference("task", "contract-failure"))
        finally:
            fake.fail = False

    try:
        run_tracker_contract(factory, failure_probe=failure_probe)
    finally:
        for tracker in trackers:
            tracker.close()
    assert len(fake.issues) == 3
    assert len(fake.labels) == 3


def test_reconciler_creates_issues_once_with_parent_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeLinear()
    _install(monkeypatch, fake)
    store = _MemoryMappingStore()
    plan = _small_plan()

    first_tracker = LinearTracker(".", _config())
    try:
        first = reconcile_plan(plan, first_tracker, store)
    finally:
        first_tracker.close()
    assert (first.created, first.updated, first.unchanged, first.failed) == (4, 0, 0, 0)
    assert len(fake.issues) == 4
    by_title = {issue["title"]: issue for issue in fake.issues.values()}
    plan_issue = by_title["linear-sync"]
    wave_issue = by_title["linear-sync — Wave 1: Foundation"]
    write_client = by_title["Write the client"]
    add_tracker = by_title["Add the tracker"]
    assert plan_issue["parent_id"] is None
    assert wave_issue["parent_id"] == plan_issue["id"]
    assert write_client["parent_id"] == wave_issue["id"]
    assert add_tracker["parent_id"] == wave_issue["id"]
    assert plan_issue["state_id"] == "state-progress"
    assert wave_issue["state_id"] == "state-progress"
    assert write_client["state_id"] == "state-todo"
    assert add_tracker["state_id"] == "state-done"

    issues_before = deepcopy(fake.issues)
    writes_before = len(fake.writes)
    second_tracker = LinearTracker(".", _config())
    try:
        second = reconcile_plan(plan, second_tracker, store)
    finally:
        second_tracker.close()
    assert (second.created, second.updated, second.unchanged, second.failed) == (0, 0, 4, 0)
    assert fake.issues == issues_before
    assert len(fake.writes) == writes_before


def test_reconciler_dry_run_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeLinear()
    _install(monkeypatch, fake)
    store = _MemoryMappingStore()
    plan = _small_plan()

    dry_tracker = LinearTracker(".", _config())
    try:
        dry = reconcile_plan(plan, dry_tracker, store, dry_run=True)
    finally:
        dry_tracker.close()
    assert (dry.created, dry.updated, dry.unchanged, dry.failed) == (4, 0, 0, 0)
    assert fake.issues == {}
    assert fake.labels == {}
    assert fake.attachments == {}
    assert fake.writes == []

    sync_tracker = LinearTracker(".", _config())
    try:
        synced = reconcile_plan(plan, sync_tracker, store)
    finally:
        sync_tracker.close()
    assert (synced.created, synced.updated, synced.unchanged, synced.failed) == (
        4, 0, 0, 0
    )
    fake.writes.clear()
    issues_before = deepcopy(fake.issues)
    labels_before = deepcopy(fake.labels)
    revised = deepcopy(plan)
    revised["intent"] = "Mirror the revised plan into Linear"
    revised["waves"][0]["tasks"][0]["title"] = "Rewrite the client"

    changed_tracker = LinearTracker(".", _config())
    try:
        changed = reconcile_plan(revised, changed_tracker, store, dry_run=True)
    finally:
        changed_tracker.close()
    assert (changed.created, changed.updated, changed.unchanged, changed.failed) == (
        0, 2, 2, 0
    )
    assert fake.issues == issues_before
    assert fake.labels == labels_before
    assert fake.writes == []
