from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx
import pytest

from snodo.trackers import Tracker
from snodo.trackers.conformance import run_tracker_contract
from snodo_tracker_jira.client import JiraClient
from snodo_tracker_jira.tracker import JiraTracker


class _FakeJira:
    """In-memory implementation of the Jira REST resources used by JiraClient."""

    def __init__(self, flavor: str) -> None:
        self.api = "3" if flavor == "cloud" else "2"
        self.prefix = f"/rest/api/{self.api}"
        self.issues: dict[str, dict[str, Any]] = {}
        self.next_id = 1
        self.statuses = ("To Do", "In Progress", "Done", "Blocked", "Errored", "Unmerged")

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        issue_path = f"{self.prefix}/issue"
        search_path = f"{self.prefix}/search/jql" if self.api == "3" else f"{self.prefix}/search"
        if path == search_path and request.method == "GET":
            labels = re.findall(r'labels = "([^"]+)"', request.url.params["jql"])
            matches = [
                {"key": key, "fields": {"summary": issue["summary"], "status": {"name": issue["status"]}}}
                for key, issue in self.issues.items()
                if set(labels).issubset(issue["labels"])
            ]
            if self.api == "3":
                return httpx.Response(200, json={"issues": matches, "nextPageToken": None, "isLast": True})
            return httpx.Response(200, json={"issues": matches})
        if path == issue_path and request.method == "POST":
            fields = json.loads(request.content)["fields"]
            key = f"ABC-{self.next_id}"
            self.next_id += 1
            self.issues[key] = {
                "summary": fields["summary"],
                "description": fields.get("description"),
                "labels": fields.get("labels", []),
                "status": self.statuses[0],
                "transitions": [],
                "remote_links": [],
            }
            return httpx.Response(201, json={"key": key})
        match = re.fullmatch(re.escape(issue_path) + r"/([^/]+)(?:/(transitions|remotelink))?", path)
        if not match:
            return httpx.Response(404, json={"errorMessages": ["not found"]})
        key, resource = match.groups()
        issue = self.issues.get(key)
        if issue is None:
            return httpx.Response(404, json={"errorMessages": ["issue not found"]})
        if resource is None and request.method == "GET":
            return httpx.Response(200, json={
                "key": key,
                "self": f"https://jira.example{issue_path}/{key}",
                "fields": {"status": {"name": issue["status"]}, "summary": issue["summary"],
                           "description": issue["description"]},
            })
        if resource is None and request.method == "PUT":
            issue.update(json.loads(request.content)["fields"])
            return httpx.Response(204)
        if resource == "transitions" and request.method == "GET":
            return httpx.Response(200, json={
                "transitions": [
                    {"id": str(index), "to": {"name": status}}
                    for index, status in enumerate(self.statuses)
                ]
            })
        if resource == "transitions" and request.method == "POST":
            transition_id = int(json.loads(request.content)["transition"]["id"])
            issue["status"] = self.statuses[transition_id]
            issue["transitions"].append(issue["status"])
            return httpx.Response(204)
        if resource == "remotelink" and request.method == "POST":
            issue["remote_links"].append(json.loads(request.content)["object"])
            return httpx.Response(201, json={"id": len(issue["remote_links"])})
        return httpx.Response(404, json={"errorMessages": ["unsupported request"]})


@pytest.mark.parametrize("flavor", ["cloud", "datacenter"])
def test_jira_tracker_conforms(flavor: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JIRA_API_TOKEN", "fake-token")
    monkeypatch.setenv("JIRA_EMAIL", "fake@example.com")
    fake = _FakeJira(flavor)

    def client_factory(base_url: str, actual_flavor: str, credentials: Any) -> JiraClient:
        return JiraClient(base_url, actual_flavor, credentials, transport=httpx.MockTransport(fake))

    monkeypatch.setattr("snodo_tracker_jira.tracker.JiraClient", client_factory)

    def factory(root: Path, config: Mapping[str, Any]) -> Tracker:
        return JiraTracker(root, {**config, "site": "https://jira.example", "project_key": "ABC",
                                  "flavor": flavor, "email": "env:JIRA_EMAIL",
                                  "token": "env:JIRA_API_TOKEN",
                                  "status_mapping": {
                                      "pending": "To Do", "in_progress": "In Progress",
                                      "completed": "Done", "blocked": "Blocked",
                                      "errored": "Errored", "unmerged": "Unmerged",
                                  }})

    run_tracker_contract(factory)
