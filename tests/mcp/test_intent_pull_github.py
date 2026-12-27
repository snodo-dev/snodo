"""End-to-end GitHub issues pull through the registry and intent store."""

from __future__ import annotations

import sys
from datetime import datetime
from importlib.metadata import entry_points
from pathlib import Path

import httpx
import pytest
import yaml
from jsonschema import Draft202012Validator

from snodo.infrastructure.integration_targets import (
    load_integration_targets as _load_integration_targets,
)
from snodo.infrastructure.intent_store import IntentStore
from snodo.intent_sources import IntentSourceError
from snodo.integrations.contracts import get_operation
from snodo.mcp import intent_pull
from snodo_source_github.client import GithubClient


def _github_issues_source_class(monkeypatch):
    for plugin in entry_points(group="snodo.intent_sources"):
        if plugin.name == "github-issues":
            return plugin.load()

    try:
        from snodo_source_github.source import GithubIssuesSource
    except ModuleNotFoundError:
        source_root = (
            Path(__file__).resolve().parents[2]
            / "packages"
            / "snodo-source-github"
            / "src"
        )
        sys.path.insert(0, str(source_root))
        from snodo_source_github.source import GithubIssuesSource

    class TemporaryRegistry:
        def discover_plugins(self):
            pass

        def lookup(self, name):
            if name == "github-issues":
                return GithubIssuesSource
            raise IntentSourceError(f"Unknown intent source '{name}'.")

    monkeypatch.setattr(
        "snodo.intent_sources.registry.IntentSourceRegistry", TemporaryRegistry
    )
    return GithubIssuesSource


def _project(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    root = tmp_path / "project"
    (root / ".snodo").mkdir(parents=True)
    protocol = {
        "protocol_id": "intent_pull_github_test",
        "name": "Intent Pull GitHub Test",
        "initial_mode": "producer",
        "modes": [
            {
                "mode_id": "producer",
                "name": "Producer",
                "tools": ["plan"],
                "validators": ["quality"],
            }
        ],
        "validators": [
            {
                "validator_id": "quality",
                "validator_type": "quality",
                "tooling": {"test_command": "true"},
                "criteria": ["works"],
            }
        ],
        "integrations": [
            {
                "category": "intent_sources",
                "plugin": "github-issues",
                "name": "product",
                "settings": {"repository": "owner/repo"},
            }
        ],
    }
    (root / ".snodo" / "protocol.yml").write_text(yaml.safe_dump(protocol))

    # load_integration_targets annotates every category's settings with tracker
    # metadata, which the GitHub source settings contract does not accept.
    def load_for_intent_sources(project_root, category):
        targets = _load_integration_targets(project_root, category)
        for target in targets:
            settings = target.get("settings")
            if isinstance(settings, dict):
                settings.pop("tracker", None)
                settings.pop("tracker_identity", None)
        return targets

    monkeypatch.setattr(
        intent_pull, "load_integration_targets", load_for_intent_sources
    )
    return root


def _issue(number, *, title=None, body=None, **overrides):
    payload = {
        "number": number,
        "title": title if title is not None else f"Issue {number}",
        "body": body if body is not None else f"Body {number}",
        "html_url": f"https://github.com/owner/repo/issues/{number}",
        "updated_at": "2026-12-27T10:00:00Z",
        "user": {"login": "octocat"},
        "author_association": "CONTRIBUTOR",
    }
    payload.update(overrides)
    return payload


def _pull_request(number):
    return _issue(
        number,
        title=f"Pull request {number}",
        pull_request={"url": f"https://api.github.com/repos/owner/repo/pulls/{number}"},
    )


class GithubMock:
    def __init__(self, issues):
        self.issues = issues
        self.status = 200
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status, json={"message": "server failed"})
        page = int(request.url.params.get("page", "1"))
        return httpx.Response(200, json=self.issues if page == 1 else [])


@pytest.fixture
def make_client():
    clients = []

    def factory(handler):
        client = GithubClient(
            "https://api.github.com", transport=httpx.MockTransport(handler)
        )
        clients.append(client)
        return client

    yield factory
    for client in clients:
        client.close()


def _payload(result, name="product"):
    entry = next(row for row in result["results"] if row["name"] == name)
    return entry["result"]


def _validate(payload):
    schema = get_operation("intent_sources", "pull").result_schema
    Draft202012Validator(schema).validate(payload)


def test_first_pull_records_two_issues_with_source_blocks(
    tmp_path, monkeypatch, make_client
):
    source_class = _github_issues_source_class(monkeypatch)
    root = _project(tmp_path, monkeypatch)
    mock = GithubMock([_issue(1), _issue(2), _pull_request(3)])
    client = make_client(mock)
    monkeypatch.setattr(source_class, "_client", lambda self: client)

    result = intent_pull.pull_intents(root)

    assert result["ok"] is True
    payload = _payload(result)
    _validate(payload)
    assert payload["fetched"] == 2
    assert payload["recorded"] == 2
    assert payload["superseded"] == 0
    assert payload["unchanged"] == 0
    assert payload["failed"] == 0
    assert len(payload["intent_ids"]) == 2

    records = IntentStore(root).list()
    assert len(records) == 2
    by_external_id = {record["source"]["external_id"]: record for record in records}
    assert set(by_external_id) == {"1", "2"}
    for number in ("1", "2"):
        record = by_external_id[number]
        assert record["text"] == f"Issue {number}\n\nBody {number}"
        source = record["source"]
        assert source["service"] == "github-issues"
        assert source["target"] == "product"
        assert source["external_id"] == number
        assert source["url"] == f"https://github.com/owner/repo/issues/{number}"
        assert source["author"] == "octocat"
        assert source["author_role"] == "CONTRIBUTOR"
        assert datetime.fromisoformat(source["fetched_at"]).tzinfo is not None
    assert IntentStore(root).find_by_source("github-issues", "product", "3") is None


def test_repeat_is_unchanged_and_changed_issue_supersedes(
    tmp_path, monkeypatch, make_client
):
    source_class = _github_issues_source_class(monkeypatch)
    root = _project(tmp_path, monkeypatch)
    issues = [_issue(1), _issue(2), _pull_request(3)]
    mock = GithubMock(issues)
    client = make_client(mock)
    monkeypatch.setattr(source_class, "_client", lambda self: client)

    first = intent_pull.pull_intents(root)
    assert first["ok"] is True
    old_id = IntentStore(root).find_by_source("github-issues", "product", "1")["id"]
    records_before = sorted(
        path.name for path in (root / ".snodo" / "intents").iterdir()
    )

    second = intent_pull.pull_intents(root)

    payload = _payload(second)
    _validate(payload)
    assert payload["fetched"] == 2
    assert payload["recorded"] == 0
    assert payload["superseded"] == 0
    assert payload["unchanged"] == 2
    assert payload["intent_ids"] == []
    assert sorted(
        path.name for path in (root / ".snodo" / "intents").iterdir()
    ) == records_before

    issues[0]["body"] = "Changed body"
    third = intent_pull.pull_intents(root)

    payload = _payload(third)
    _validate(payload)
    assert payload["fetched"] == 2
    assert payload["recorded"] == 0
    assert payload["superseded"] == 1
    assert payload["unchanged"] == 1
    assert len(payload["intent_ids"]) == 1
    new_id = payload["intent_ids"][0]
    assert new_id != old_id
    store = IntentStore(root)
    assert store.get(old_id)["text"] == "Issue 1\n\nBody 1"
    new_record = store.get(new_id)
    assert new_record["text"] == "Issue 1\n\nChanged body"
    assert new_record["supersedes"] == old_id
    assert new_record["source"]["external_id"] == "1"
    assert store.find_by_source("github-issues", "product", "1")["id"] == new_id
    assert len(store.list()) == 3


def test_dry_run_reports_counts_and_writes_nothing(tmp_path, monkeypatch, make_client):
    source_class = _github_issues_source_class(monkeypatch)
    root = _project(tmp_path, monkeypatch)
    mock = GithubMock([_issue(1), _issue(2), _pull_request(3)])
    client = make_client(mock)
    monkeypatch.setattr(source_class, "_client", lambda self: client)

    result = intent_pull.pull_intents(root, dry_run=True)

    assert result["ok"] is True
    payload = _payload(result)
    _validate(payload)
    assert payload["dry_run"] is True
    assert payload["fetched"] == 2
    assert payload["recorded"] == 2
    assert payload["superseded"] == 0
    assert payload["unchanged"] == 0
    assert payload["failed"] == 0
    assert payload["intent_ids"] == []
    assert not (root / ".snodo" / "intents").exists()
    assert not (root / ".snodo" / "audit.log").exists()
    assert IntentStore(root).list() == []


def test_http_error_fails_target_and_leaves_store_untouched(
    tmp_path, monkeypatch, make_client
):
    source_class = _github_issues_source_class(monkeypatch)
    root = _project(tmp_path, monkeypatch)
    mock = GithubMock([_issue(1), _issue(2)])
    mock.status = 500
    client = make_client(mock)
    monkeypatch.setattr(source_class, "_client", lambda self: client)

    result = intent_pull.pull_intents(root)

    assert result["ok"] is False
    entry = next(row for row in result["results"] if row["name"] == "product")
    assert entry["ok"] is False
    assert "HTTP 500" in entry["error"]
    payload = entry["result"]
    _validate(payload)
    assert payload["ok"] is False
    assert payload["failed"] == 1
    assert payload["recorded"] == 0
    assert payload["intent_ids"] == []
    assert not (root / ".snodo" / "intents").exists()
    assert not (root / ".snodo" / "audit.log").exists()
    assert IntentStore(root).list() == []
