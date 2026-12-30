"""Mocked API tests for the GitLab code-host plugin."""

import json
from importlib.metadata import entry_points
from unittest.mock import MagicMock, patch

import pytest

from snodo.providers.base import ProviderError
from snodo_provider_gitlab import GitLabProvider


@pytest.fixture
def provider():
    with patch("snodo_provider_gitlab.gitlab") as client_module:
        client = client_module.Gitlab.return_value
        project = client.projects.get.return_value
        project.default_branch = "main"
        instance = GitLabProvider(metadata={"gitlab_repo": "group/project"}, token="token")
        instance._mock_project = project
        yield instance


def test_entry_point_resolves_provider():
    point = next(ep for ep in entry_points(group="snodo.providers") if ep.name == "gitlab")
    assert point.load() is GitLabProvider


@pytest.mark.parametrize("url", [
    "git@gitlab.com:group/project.git",
    "https://gitlab.com/group/project.git",
])
def test_claims_gitlab_remotes(url):
    assert GitLabProvider.claims_remote(url)


def test_does_not_claim_github_remote():
    assert not GitLabProvider.claims_remote("git@github.com:group/project.git")


def test_create_mr_uses_default_or_explicit_target(provider):
    provider._mock_project.mergerequests.create.return_value.iid = 42
    assert provider.create_change_request("feature", "title", "body") == "42"
    provider._mock_project.mergerequests.create.assert_called_once_with({
        "source_branch": "feature", "target_branch": "main", "title": "title", "description": "body",
    })
    provider.create_change_request("branch", "title", "body", "release")
    assert provider._mock_project.mergerequests.create.call_args.args[0]["target_branch"] == "release"


def test_create_mr_adds_snodo_label(provider):
    mr = provider._mock_project.mergerequests.create.return_value
    mr.iid = 42
    mr.labels = []
    assert provider.create_change_request("feature", "title", "body") == "42"
    provider._mock_project.labels.get.assert_called_once_with("snodo")
    assert mr.labels == ["snodo"]
    mr.save.assert_called_once_with()


def test_create_mr_creates_missing_label(provider):
    provider._mock_project.labels.get.side_effect = Exception("missing")
    mr = provider._mock_project.mergerequests.create.return_value
    mr.iid = 42
    mr.labels = []
    assert provider.create_change_request("feature", "title", "body") == "42"
    provider._mock_project.labels.create.assert_called_once_with({"name": "snodo", "color": "#6f42c1"})


def test_create_mr_label_failure_keeps_reference(provider):
    provider._mock_project.labels.get.side_effect = Exception("missing")
    provider._mock_project.labels.create.side_effect = PermissionError("forbidden")
    mr = provider._mock_project.mergerequests.create.return_value
    mr.iid = 42
    assert provider.create_change_request("feature", "title", "body") == "42"


def test_diff_is_rendered(provider):
    mr = provider._mock_project.mergerequests.get.return_value
    mr.changes.return_value = {"changes": [{"old_path": "a", "new_path": "a", "diff": "+ok"}]}
    assert "diff --git a/a b/a\n+ok" == provider.read_change_request_diff("42")
    provider._mock_project.mergerequests.get.assert_called_with(42)


def test_comment_approval_changes_and_merge(provider):
    mr = provider._mock_project.mergerequests.get.return_value
    mr.discussions.create.return_value.id = "note-1"
    mr.merge.return_value = {"sha": "123456789abcdef"}
    assert provider.post_change_request_comment("42", "hello") == "note-1"
    assert provider.approve_change_request("42").endswith("approved")
    assert provider.request_change_request_changes("42", "fix this").endswith("changes requested")
    assert "12345678" in provider.merge_change_request("42")
    assert mr.approve.called and mr.unapprove.called and mr.merge.called
    assert mr.discussions.create.call_count == 2


def test_discussion_returns_contract_json(provider):
    mr = provider._mock_project.mergerequests.get.return_value
    mr.title = "Change"
    mr.description = "Adds the new flow"
    mr.discussions.list.return_value = [MagicMock(attributes={"notes": [
        {"author": {"username": "alice"}, "body": "hello", "system": False},
    ]})]
    payload = json.loads(provider.read_change_request_discussion("42"))
    assert payload == {
        "title": "Change",
        "description": "Adds the new flow",
        "comments": [{"author": "alice", "body": "hello"}],
        "reviews": [],
    }


def test_discussion_returns_empty_description(provider):
    mr = provider._mock_project.mergerequests.get.return_value
    mr.title = "Change"
    mr.description = None
    mr.discussions.list.return_value = []
    payload = json.loads(provider.read_change_request_discussion("42"))
    assert payload["description"] == ""


def test_missing_token_names_environment_variable(tmp_path):
    with patch.dict("os.environ", {}, clear=True), patch("snodo.config.resolve_home", return_value=tmp_path):
        with pytest.raises(ProviderError, match=r"metadata.gitlab_token.*GITLAB_TOKEN.*credentials.gitlab"):
            GitLabProvider(metadata={"gitlab_repo": "group/project"}, token="")


def test_named_gitlab_credential(tmp_path, monkeypatch):
    (tmp_path / "config.yml").write_text("credentials:\n  gitlab:\n    api_key: named-token\n")
    monkeypatch.delenv("GITLAB_TOKEN", raising=False)
    with patch("snodo.config.resolve_home", return_value=tmp_path), patch("snodo_provider_gitlab.gitlab") as client:
        GitLabProvider(metadata={"gitlab_repo": "group/project"})
        client.Gitlab.assert_called_once_with("https://gitlab.com", private_token="named-token")


@pytest.mark.parametrize(("explicit", "metadata_token", "env_token", "expected"), [
    ("explicit", "metadata", "environment", "explicit"),
    (None, "metadata", "environment", "metadata"),
    (None, None, "environment", "environment"),
])
def test_token_precedence_skips_config(monkeypatch, explicit, metadata_token, env_token, expected):
    monkeypatch.setenv("GITLAB_TOKEN", env_token)
    with patch("snodo.config.ConfigManager") as manager, patch("snodo_provider_gitlab.gitlab") as client:
        GitLabProvider(metadata={"gitlab_repo": "group/project", "gitlab_token": metadata_token}, token=explicit)
        client.Gitlab.assert_called_once_with("https://gitlab.com", private_token=expected)
        manager.assert_not_called()


def test_named_credential_failure_is_sanitized(tmp_path, monkeypatch, caplog):
    (tmp_path / "config.yml").write_text(
        "credentials:\n  gitlab:\n    api_key_ref: 'command:missing-executable secret-argument'\n"
    )
    monkeypatch.delenv("GITLAB_TOKEN", raising=False)
    with patch("snodo.config.resolve_home", return_value=tmp_path):
        with pytest.raises(ProviderError) as error:
            GitLabProvider(metadata={"gitlab_repo": "group/project"})
    assert "credentials.gitlab" in str(error.value)
    assert "command:missing-executable" in str(error.value)
    assert "secret-argument" not in str(error.value)
    assert "secret-argument" not in caplog.text
    assert error.value.__suppress_context__

