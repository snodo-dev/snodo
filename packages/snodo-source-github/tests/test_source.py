from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages/snodo-core/src"))
sys.path.insert(0, str(ROOT / "packages/snodo-tools/src"))
sys.path.insert(0, str(ROOT / "packages/snodo-source-github/src"))

from snodo.intent_sources import IntentSource, IntentSourceError, SourceItem  # noqa: E402
from snodo_source_github import source as source_module  # noqa: E402
from snodo_source_github.settings import GithubSourceSettings  # noqa: E402
from snodo_source_github.source import GithubIssuesSource  # noqa: E402

BASE = {"repository": "owner/repo"}


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[str, ...], int]] = []
        self.items = [
            SourceItem(
                external_id="1",
                title="First",
                body="Body",
                url="https://github.com/owner/repo/issues/1",
                updated_at="2026-01-02T03:04:05Z",
            )
        ]
        self.error: Exception | None = None

    def list_issues(self, repository, labels, limit):
        self.calls.append((repository, tuple(labels), limit))
        if self.error is not None:
            raise self.error
        return self.items


def test_declares_pull_operation():
    assert isinstance(GithubIssuesSource, type)
    assert issubclass(GithubIssuesSource, IntentSource)
    assert GithubIssuesSource.operations == frozenset({"pull"})


def test_construction_with_valid_settings_touches_no_secret(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "hidden-token")

    def fail(self):
        raise AssertionError("token must not be resolved at construction")

    monkeypatch.setattr(GithubSourceSettings, "resolve_token", fail)
    source = GithubIssuesSource(ROOT, BASE)

    assert source.project_root == ROOT
    assert source.settings.repository == "owner/repo"
    assert source.settings.labels == ()


def test_list_items_returns_client_items(monkeypatch):
    source = GithubIssuesSource(ROOT, {**BASE, "labels": ["bug", "help wanted"]})
    fake = FakeClient()
    monkeypatch.setattr(source, "_client", lambda: fake)

    items = source.list_items(7)

    assert items == fake.items
    assert fake.calls == [("owner/repo", ("bug", "help wanted"), 7)]


def test_client_errors_surface_as_intent_source_errors(monkeypatch):
    source = GithubIssuesSource(ROOT, BASE)
    fake = FakeClient()
    fake.error = IntentSourceError("GitHub request failed (HTTP 401)")
    monkeypatch.setattr(source, "_client", lambda: fake)

    with pytest.raises(IntentSourceError, match="HTTP 401"):
        source.list_items(5)


def test_unexpected_client_errors_surface_as_intent_source_errors(monkeypatch):
    source = GithubIssuesSource(ROOT, BASE)
    fake = FakeClient()
    fake.error = RuntimeError("boom")
    monkeypatch.setattr(source, "_client", lambda: fake)

    with pytest.raises(IntentSourceError, match="RuntimeError"):
        source.list_items(5)


@pytest.mark.parametrize("config", [
    {},
    {"repository": "invalid"},
    {**BASE, "unknown": True},
    {**BASE, "token": "literal-secret"},
])
def test_settings_errors_are_raised_from_constructor(config):
    with pytest.raises(IntentSourceError):
        GithubIssuesSource(ROOT, config)


def test_non_mapping_config_is_rejected_from_constructor():
    with pytest.raises(IntentSourceError, match="settings"):
        GithubIssuesSource(ROOT, [])


def test_token_is_resolved_only_when_list_items_runs(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "hidden-token")
    created = []

    class RecordingClient:
        def __init__(self, api_url, token=None, transport=None):
            created.append((api_url, token, transport))

        def list_issues(self, repository, labels, limit):
            return []

    monkeypatch.setattr(source_module, "GithubClient", RecordingClient)
    source = GithubIssuesSource(ROOT, BASE)

    assert created == []

    assert source.list_items(3) == []
    assert created == [("https://api.github.com", "hidden-token", None)]
