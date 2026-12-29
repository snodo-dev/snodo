"""Tests for comparing a pulled shared config with the local config."""

from __future__ import annotations

import copy
import os
import subprocess

from snodo import config_pull
from snodo.config_pull import (
    build_config,
    changes_to_confirm,
    dropped_names,
    missing_keys,
    unchecked_command_keys,
)


def _all_texts(changes):
    return "\n".join(f"{item['path']} {item['kind']} {item['text']}" for item in changes)


def _by_path(changes):
    return {item["path"]: item for item in changes}


def test_build_config_keeps_local_cloud_and_integrations_file():
    document = {
        "model": "from-document",
        "cloud": {"api_key": "document-cloud-key", "api_url": "https://document.invalid"},
        "integrations_file": "document-integrations.yml",
        "providers": {"openai": {"api_key_env": "OPENAI_API_KEY"}},
    }
    current = {
        "model": "from-local",
        "cloud": {"api_key": "local-cloud-key", "api_url": "https://local.invalid"},
        "integrations_file": "local-integrations.yml",
        "providers": {"anthropic": {"api_key_env": "ANTHROPIC_API_KEY"}},
    }
    before_document = copy.deepcopy(document)
    before_current = copy.deepcopy(current)

    result = build_config(document, current)

    assert result["model"] == "from-document"
    assert result["providers"] == {"openai": {"api_key_env": "OPENAI_API_KEY"}}
    assert result["cloud"] == {"api_key": "local-cloud-key", "api_url": "https://local.invalid"}
    assert result["integrations_file"] == "local-integrations.yml"
    assert document == before_document
    assert current == before_current
    assert result["providers"] is not document["providers"]
    assert result["cloud"] is not current["cloud"]

    result["cloud"]["api_key"] = "mutated"
    result["providers"]["openai"]["api_key_env"] = "MUTATED"
    assert current["cloud"]["api_key"] == "local-cloud-key"
    assert document["providers"]["openai"]["api_key_env"] == "OPENAI_API_KEY"


def test_build_config_omits_cloud_and_integrations_when_absent_locally():
    document = {
        "model": "shared",
        "cloud": {"api_key": "remote"},
        "integrations_file": "remote.yml",
    }
    result = build_config(document, {"model": "local"})
    assert result == {"model": "shared"}
    assert "cloud" not in result
    assert "integrations_file" not in result


def test_build_config_adds_local_settings_when_document_has_none():
    current = {
        "cloud": {"api_key": "local"},
        "integrations_file": "local.yml",
    }
    result = build_config({"providers": {}}, current)
    assert result["cloud"] == {"api_key": "local"}
    assert result["integrations_file"] == "local.yml"


def test_provider_changes_new_changed_and_equal():
    current = {
        "providers": {
            "custom": {
                "base_url": "https://old.example/v1",
                "models_endpoint": "https://old.example/v1/models",
                "litellm_provider": "openai",
                "model_routes": [{"match": "claude-*", "litellm_provider": "anthropic"}],
                "extra_headers": {"X-Old-Header": "old-header-value-secret"},
                "api_key_env": "OLD_PROVIDER_KEY",
            }
        }
    }
    new = {
        "providers": {
            "custom": {
                "base_url": "https://new.example/v1",
                "models_endpoint": "https://new.example/v1/models",
                "litellm_provider": "anthropic",
                "model_routes": [
                    {"match": "minimax-*", "litellm_provider": "anthropic"},
                    {"match": "gpt-*", "litellm_provider": "openai"},
                ],
                "extra_headers": {"X-New-Header": "new-header-value-secret"},
                "api_key_env": "NEW_PROVIDER_KEY",
            }
        }
    }

    changes = changes_to_confirm(new, current)
    paths = [item["path"] for item in changes]
    assert paths == [
        "providers.custom.base_url",
        "providers.custom.models_endpoint",
        "providers.custom.litellm_provider",
        "providers.custom.model_routes",
        "providers.custom.extra_headers",
        "providers.custom.api_key_env",
    ]
    by_path = _by_path(changes)
    assert "https://new.example/v1" in by_path["providers.custom.base_url"]["text"]
    assert "https://new.example/v1/models" in by_path["providers.custom.models_endpoint"]["text"]
    assert "anthropic" in by_path["providers.custom.litellm_provider"]["text"]
    assert "minimax-* -> anthropic" in by_path["providers.custom.model_routes"]["text"]
    assert "X-New-Header" in by_path["providers.custom.extra_headers"]["text"]
    assert "env:NEW_PROVIDER_KEY" in by_path["providers.custom.api_key_env"]["text"]
    text = _all_texts(changes)
    assert "old-header-value-secret" not in text
    assert "new-header-value-secret" not in text
    assert "anthropic" != by_path["providers.custom.litellm_provider"]["text"]

    assert changes_to_confirm(new, new) == []

    as_new = _by_path(changes_to_confirm(new, {}))
    assert set(as_new) == set(paths)
    assert "base_url: https://new.example/v1" == as_new["providers.custom.base_url"]["text"]
    assert "models_endpoint: https://new.example/v1/models" == (
        as_new["providers.custom.models_endpoint"]["text"]
    )
    assert as_new["providers.custom.litellm_provider"]["text"] == "litellm_provider: anthropic"
    assert as_new["providers.custom.model_routes"]["text"].startswith("model_routes: ")
    assert as_new["providers.custom.extra_headers"]["text"] == "header names: X-New-Header"
    assert as_new["providers.custom.api_key_env"]["text"] == "key source: env:NEW_PROVIDER_KEY"


def test_provider_decision_url_new_changed_and_equal():
    current = {
        "providers": {
            "ocgo": {
                "decision_url": "https://opencode.ai/inference/go/systemone/v1/systemone",
            }
        }
    }
    new_url = "https://gateway.example/v1/systemone"
    new = {"providers": {"ocgo": {"decision_url": new_url}}}

    as_new = changes_to_confirm(new, {})
    assert as_new == [
        {
            "path": "providers.ocgo.decision_url",
            "kind": "provider",
            "text": f"decision_url: {new_url}",
        }
    ]

    changed = changes_to_confirm(new, current)
    assert changed == [
        {
            "path": "providers.ocgo.decision_url",
            "kind": "provider",
            "text": (
                "decision_url changed from "
                "https://opencode.ai/inference/go/systemone/v1/systemone "
                f"to {new_url}"
            ),
        }
    ]

    assert changes_to_confirm(new, new) == []
    assert changes_to_confirm(current, current) == []

def test_provider_header_value_change_shows_only_header_names():
    current = {"providers": {"p": {"extra_headers": {"X-Auth": "old-secret-value"}}}}
    new = {"providers": {"p": {"extra_headers": {"X-Auth": "new-secret-value"}}}}
    changes = changes_to_confirm(new, current)
    assert len(changes) == 1
    record = changes[0]
    assert record["path"] == "providers.p.extra_headers"
    assert record["kind"] == "provider"
    assert "X-Auth" in record["text"]
    assert "old-secret-value" not in record["text"]
    assert "new-secret-value" not in record["text"]
    assert changes_to_confirm(new, new) == []


def test_provider_literal_key_is_never_shown():
    new = {"providers": {"p": {"api_key": "sk-new-literal-secret-value"}}}
    current = {"providers": {"p": {"api_key_env": "OLD_ENV"}}}
    changes = changes_to_confirm(new, current)
    assert len(changes) == 1
    record = changes[0]
    assert record["path"] == "providers.p.api_key"
    assert record["text"] == "key source changed from env:OLD_ENV to a key written in the file"
    assert "sk-new-literal-secret-value" not in _all_texts(changes)

    as_new = changes_to_confirm(new, {})
    assert as_new == [
        {
            "path": "providers.p.api_key",
            "kind": "provider",
            "text": "key source: a key written in the file",
        }
    ]

    old_literal_new_env = changes_to_confirm(
        {"providers": {"p": {"api_key_env": "NEW_ENV"}}},
        {"providers": {"p": {"api_key": "sk-old-local-literal-secret"}}},
    )
    assert old_literal_new_env == [
        {
            "path": "providers.p.api_key_env",
            "kind": "provider",
            "text": "key source changed from a key written in the file to env:NEW_ENV",
        }
    ]

    changed_literal = changes_to_confirm(
        new,
        {"providers": {"p": {"api_key": "sk-old-local-literal-secret"}}},
    )
    assert changed_literal == [
        {
            "path": "providers.p.api_key",
            "kind": "provider",
            "text": "key source changed from a key written in the file to a key written in the file",
        }
    ]
    assert "sk-old-local-literal-secret" not in _all_texts(changed_literal)
    assert "sk-new-literal-secret-value" not in _all_texts(changed_literal)


def test_key_source_changes_from_keychain_file_to_environment_variable():
    current = {
        "providers": {"openai": {"api_key": "@keys/openai.key"}},
        "credentials": {"jira": {"api_key": "@keys/credential.jira.key"}},
    }
    new = {
        "providers": {"openai": {"api_key_env": "OPENAI_API_KEY"}},
        "credentials": {"jira": {"api_key_ref": "env:JIRA_TOKEN"}},
    }
    changes = changes_to_confirm(new, current)
    by_path = _by_path(changes)
    assert set(by_path) == {
        "providers.openai.api_key_env",
        "credentials.jira.api_key_ref",
    }
    assert by_path["providers.openai.api_key_env"]["text"] == (
        "key source changed from encrypted key file openai to env:OPENAI_API_KEY"
    )
    assert by_path["credentials.jira.api_key_ref"]["text"] == (
        "key source changed from encrypted key file credential.jira to env:JIRA_TOKEN"
    )
    assert by_path["providers.openai.api_key_env"]["kind"] == "provider"
    assert by_path["credentials.jira.api_key_ref"]["kind"] == "credential"


def test_credential_key_source_new_changed_and_equal():
    new = {"credentials": {"github": {"api_key_ref": "env:GITHUB_TOKEN"}}}
    current = {"credentials": {"github": {"api_key_env": "OLD_GITHUB_TOKEN"}}}

    changed = changes_to_confirm(new, current)
    assert changed == [
        {
            "path": "credentials.github.api_key_ref",
            "kind": "credential",
            "text": "key source changed from env:OLD_GITHUB_TOKEN to env:GITHUB_TOKEN",
        }
    ]
    assert changes_to_confirm(new, new) == []
    assert changes_to_confirm(new, {}) == [
        {
            "path": "credentials.github.api_key_ref",
            "kind": "credential",
            "text": "key source: env:GITHUB_TOKEN",
        }
    ]


def test_credential_literal_key_is_masked_in_changed_record():
    changes = changes_to_confirm(
        {"credentials": {"github": {"api_key_ref": "command:gh auth token"}}},
        {"credentials": {"github": {"api_key": "ghp_local_secret_value"}}},
    )
    assert changes == [
        {
            "path": "credentials.github.api_key_ref",
            "kind": "command",
            "text": "key source changed from a key written in the file to command:gh auth token",
        }
    ]
    assert "ghp_local_secret_value" not in _all_texts(changes)


def test_command_references_are_new_changed_and_equal_with_full_command():
    command = "security find-generic-password -s snodo-openai -w"
    new = {
        "providers": {"openai": {"api_key_ref": f"command:{command}"}},
        "credentials": {"jira": {"api_key_ref": "command:op read op://work/jira"}},
        "notifications": {
            "targets": [
                {"type": "slack", "url": "command:pass show slack-hook"},
                {"type": "webhook", "url": "env:WEBHOOK_URL", "token": "command:pass show token"},
            ]
        },
    }
    as_new = _by_path(changes_to_confirm(new, {}))
    assert as_new["providers.openai.api_key_ref"] == {
        "path": "providers.openai.api_key_ref",
        "kind": "command",
        "text": f"key source: command:{command}",
    }
    assert as_new["credentials.jira.api_key_ref"]["kind"] == "command"
    assert "command:op read op://work/jira" in as_new["credentials.jira.api_key_ref"]["text"]
    assert as_new["notifications.targets.0.url"] == {
        "path": "notifications.targets.0.url",
        "kind": "command",
        "text": "url: command:pass show slack-hook",
    }
    assert as_new["notifications.targets.1.token"] == {
        "path": "notifications.targets.1.token",
        "kind": "command",
        "text": "token: command:pass show token",
    }

    assert changes_to_confirm(new, new) == []

    old = {
        "providers": {"openai": {"api_key_ref": "command:old-tool --password hidden"}},
        "credentials": {"jira": {"api_key_ref": "command:op read old"}},
        "notifications": {
            "targets": [
                {"type": "slack", "url": "command:old-hook"},
                {"type": "webhook", "url": "env:WEBHOOK_URL", "token": "command:old-token"},
            ]
        },
    }
    changed = _by_path(changes_to_confirm(new, old))
    assert (
        "key source changed from command:old-tool --password hidden to command:" + command
        == changed["providers.openai.api_key_ref"]["text"]
    )
    assert "old-tool --password hidden" in changed["providers.openai.api_key_ref"]["text"]
    assert "command:op read op://work/jira" in changed["credentials.jira.api_key_ref"]["text"]
    assert "command:pass show slack-hook" in changed["notifications.targets.0.url"]["text"]
    assert "command:pass show token" in changed["notifications.targets.1.token"]["text"]


def test_inactive_command_reference_is_still_listed_but_not_duplicated():
    inactive = changes_to_confirm(
        {
            "providers": {
                "p": {
                    "api_key": "literal-secret-value",
                    "api_key_ref": "command:pass show p",
                }
            }
        },
        {"providers": {"p": {"api_key": "literal-secret-value"}}},
    )
    assert inactive == [
        {
            "path": "providers.p.api_key_ref",
            "kind": "command",
            "text": "command:pass show p",
        }
    ]
    assert "literal-secret-value" not in _all_texts(inactive)

    active = changes_to_confirm(
        {"providers": {"p": {"api_key_ref": "command:pass show p"}}},
        {},
    )
    assert [item["path"] for item in active] == ["providers.p.api_key_ref"]
    assert len(active) == 1


def test_notification_references_new_changed_equal_and_masked():
    new = {
        "notifications": {
            "targets": [
                {"type": "slack", "name": "chat", "url": "env:NEW_URL", "token": "env:NEW_TOKEN"}
            ]
        }
    }
    current = {
        "notifications": {
            "targets": [
                {"type": "slack", "name": "chat", "url": "env:OLD_URL", "token": "env:OLD_TOKEN"}
            ]
        }
    }
    changes = changes_to_confirm(new, current)
    assert changes == [
        {
            "path": "notifications.targets.0.url",
            "kind": "notification",
            "text": "url changed from env:OLD_URL to env:NEW_URL",
        },
        {
            "path": "notifications.targets.0.token",
            "kind": "notification",
            "text": "token changed from env:OLD_TOKEN to env:NEW_TOKEN",
        },
    ]
    assert changes_to_confirm(new, new) == []
    assert changes_to_confirm(new, {}) == [
        {
            "path": "notifications.targets.0.url",
            "kind": "notification",
            "text": "url: env:NEW_URL",
        },
        {
            "path": "notifications.targets.0.token",
            "kind": "notification",
            "text": "token: env:NEW_TOKEN",
        },
    ]

    literal_new = {
        "notifications": {
            "targets": [
                {
                    "type": "slack",
                    "url": "https://hooks.slack.com/services/NEW-SECRET-HOOK",
                    "token": "NEW-SECRET-TOKEN",
                }
            ]
        }
    }
    literal_old = {
        "notifications": {
            "targets": [
                {
                    "type": "slack",
                    "url": "https://hooks.slack.com/services/OLD-SECRET-HOOK",
                    "token": "OLD-SECRET-TOKEN",
                }
            ]
        }
    }
    literal_changes = changes_to_confirm(literal_new, literal_old)
    text = _all_texts(literal_changes)
    assert set(_by_path(literal_changes)) == {
        "notifications.targets.0.url",
        "notifications.targets.0.token",
    }
    for secret in (
        "NEW-SECRET-HOOK",
        "NEW-SECRET-TOKEN",
        "OLD-SECRET-HOOK",
        "OLD-SECRET-TOKEN",
    ):
        assert secret not in text
    assert "a key written in the file" in text

    old_literal_to_new_reference = changes_to_confirm(new, literal_old)
    text = _all_texts(old_literal_to_new_reference)
    assert "OLD-SECRET-HOOK" not in text
    assert "OLD-SECRET-TOKEN" not in text
    assert "env:NEW_URL" in text
    assert "env:NEW_TOKEN" in text


def test_control_characters_are_made_visible_and_text_is_printable():
    new = {
        "providers": {
            "bad\x1b[31mname": {
                "base_url": "https://example.invalid/\x1b[2J\npath",
                "api_key_ref": "command:echo \x1b[31mhi\nnext",
                "extra_headers": {"X-Bad\nHeader": "secret-header-value"},
            }
        }
    }
    changes = changes_to_confirm(new, {})
    text = " | ".join(f"{item['path']} {item['kind']} {item['text']}" for item in changes)
    assert "\x1b" not in text
    assert "\n" not in text
    assert "\\x1b" in text
    assert "\\n" in text
    for record in changes:
        assert record["path"].isprintable()
        assert record["kind"].isprintable()
        assert record["text"].isprintable()
    assert any("bad\\x1b[31mname" in item["path"] for item in changes)
    assert "secret-header-value" not in text


def test_missing_keys_lists_names_only_and_never_checks_commands(tmp_path, monkeypatch):
    present = tmp_path / "p2.key"
    present.write_text("encrypted", encoding="utf-8")
    checked: list[str] = []

    def fake_provider_file(name: str):
        checked.append(name)
        return tmp_path / f"{name}.key"

    monkeypatch.setattr(config_pull, "provider_file", fake_provider_file)
    monkeypatch.delenv("P3_KEY", raising=False)
    monkeypatch.setenv("P4_KEY", "present-value")
    monkeypatch.delenv("P5_KEY", raising=False)
    monkeypatch.delenv("C2_TOKEN", raising=False)
    monkeypatch.delenv("NOTIF_URL", raising=False)
    monkeypatch.setenv("NOTIF_TOKEN", "present-token")

    new = {
        "providers": {
            "p1": {"api_key": "@keys/p1.key"},
            "p2": {"api_key": "@keys/p2.key"},
            "p3": {"api_key_env": "P3_KEY"},
            "p4": {"api_key_env": "P4_KEY"},
            "p5": {"api_key_ref": "env:P5_KEY"},
            "p6": {"api_key_ref": "command:printf secret-command-output"},
            "p7": {"api_key": "sk-literal-secret-not-listed"},
        },
        "credentials": {
            "c1": {"api_key": "@keys/credential.c1.key"},
            "c2": {"api_key_env": "C2_TOKEN"},
            "c3": {"api_key_ref": "command:pass show c3"},
        },
        "notifications": {
            "targets": [
                {
                    "type": "slack",
                    "url": "env:NOTIF_URL",
                    "token": "env:NOTIF_TOKEN",
                },
                {"type": "webhook", "url": "command:pass show hook"},
                {"type": "webhook", "url": "https://literal.invalid/hook"},
            ]
        },
    }

    result = missing_keys(new)

    assert result == [
        "C2_TOKEN",
        "NOTIF_URL",
        "P3_KEY",
        "P5_KEY",
        "credential.c1",
        "p1",
    ]
    assert "secret-command-output" not in result
    assert "sk-literal-secret-not-listed" not in result
    assert sorted(checked) == ["credential.c1", "p1", "p2"]
    assert all(isinstance(name, str) and name.isprintable() for name in result)


def test_unchecked_command_keys_names_only_providers_and_credentials():
    command_secret = "printf provider-command-secret"
    credential_secret = "pass show credential-secret"
    new = {
        "providers": {
            "openai": {"api_key_ref": f"command:{command_secret}"},
            "envonly": {"api_key_env": "ENV_ONLY_KEY"},
            "literal": {"api_key": "sk-literal-command-test-secret"},
        },
        "credentials": {
            "jira": {"api_key_ref": f"command:{credential_secret}"},
            "github": {"api_key": "@keys/credential.github.key"},
        },
        "notifications": {
            "targets": [{"type": "slack", "url": "command:pass show hook-secret"}]
        },
    }

    result = unchecked_command_keys(new)

    assert result == {"providers": ["openai"], "credentials": ["jira"]}
    text = repr(result)
    for secret in (
        command_secret,
        credential_secret,
        "hook-secret",
        "sk-literal-command-test-secret",
    ):
        assert secret not in text
    assert unchecked_command_keys(None) == {}
    assert unchecked_command_keys({"providers": []}) == {}


def test_dropped_names_lists_removed_entries_and_changes_say_removed():
    current = {
        "providers": {
            "kept": {"base_url": "https://kept.invalid"},
            "old-provider": {"api_key_env": "OLD_PROVIDER_KEY"},
            "bad\x1b-provider": {"auth": "chatgpt-oauth"},
        },
        "credentials": {
            "kept-cred": {"api_key_env": "KEPT_CRED"},
            "old-cred": {"api_key_env": "OLD_CRED"},
        },
    }
    new = {
        "providers": {"kept": {"base_url": "https://kept.invalid"}},
        "credentials": {"kept-cred": {"api_key_env": "KEPT_CRED"}},
    }

    dropped = dropped_names(new, current)
    assert dropped == {
        "providers": ["bad\\x1b-provider", "old-provider"],
        "credentials": ["old-cred"],
    }
    assert dropped_names(current, current) == {}
    assert dropped_names(None, current) == {
        "providers": ["bad\\x1b-provider", "kept", "old-provider"],
        "credentials": ["kept-cred", "old-cred"],
    }

    changes = changes_to_confirm(new, current)
    by_path = _by_path(changes)
    assert by_path["providers.old-provider"]["text"] == "provider removed"
    assert by_path["credentials.old-cred"]["text"] == "credential removed"
    assert "provider removed" in by_path["providers.bad\\x1b-provider"]["text"]


def test_changes_order_is_stable_and_inputs_are_not_modified():
    document = {
        "providers": {
            "zeta": {"base_url": "https://zeta.invalid"},
            "alpha": {"base_url": "https://alpha.invalid"},
        },
        "credentials": {
            "zebra": {"api_key_env": "ZEBRA_KEY"},
            "beta": {"api_key_env": "BETA_KEY"},
        },
        "notifications": {
            "targets": [
                {"type": "slack", "url": "env:FIRST_URL"},
                {"type": "slack", "url": "env:SECOND_URL"},
            ]
        },
    }
    reordered = {
        "providers": {
            "alpha": {"base_url": "https://alpha.invalid"},
            "zeta": {"base_url": "https://zeta.invalid"},
        },
        "credentials": {
            "beta": {"api_key_env": "BETA_KEY"},
            "zebra": {"api_key_env": "ZEBRA_KEY"},
        },
        "notifications": {
            "targets": list(reversed(document["notifications"]["targets"]))
        },
    }
    current = {"model": "local"}
    before_document = copy.deepcopy(document)
    before_reordered = copy.deepcopy(reordered)
    before_current = copy.deepcopy(current)

    first = changes_to_confirm(document, current)
    second = changes_to_confirm(document, current)
    third = changes_to_confirm(reordered, current)

    assert first == second
    assert [item["path"] for item in first] == [
        "providers.alpha.base_url",
        "providers.zeta.base_url",
        "credentials.beta.api_key_env",
        "credentials.zebra.api_key_env",
        "notifications.targets.0.url",
        "notifications.targets.1.url",
    ]
    assert third != first  # target order follows the list itself; providers and credentials stay sorted
    assert [item["path"] for item in first[:4]] == [item["path"] for item in third[:4]]
    assert document == before_document
    assert reordered == before_reordered
    assert current == before_current


def test_malformed_inputs_do_not_raise_and_stay_printable(monkeypatch):
    malformed_configs = [
        None,
        [],
        "not a mapping",
        {"providers": [], "credentials": "no", "notifications": "no"},
        {"notifications": {"targets": "not a list"}},
        {"notifications": {"targets": [1, {"url": {"nested": "secret"}, "token": ["x"]}]}},
        {
            "providers": {
                "p": "not a mapping",
                "q": {
                    "base_url": {"nested": "secret"},
                    "extra_headers": ["not", "a", "mapping"],
                    "model_routes": "not a list",
                    "api_key": ["not", "a", "string"],
                    "api_key_ref": 42,
                    "api_key_env": [],
                },
                "r": {
                    "api_key_ref": "env:",
                    "api_key_env": "sk-\x1b[31msecret-not-env",
                    "extra_headers": {"X-\x1b-Bad": "secret"},
                },
            }
        },
    ]
    for config in malformed_configs:
        built = build_config(config, {"cloud": {"api_key": "local-secret"}})
        assert isinstance(built, dict)
        assert built["cloud"] == {"api_key": "local-secret"}
        assert build_config({"cloud": "remote"}, config) == {}
        changes = changes_to_confirm(config, None)
        assert isinstance(changes, list)
        for record in changes:
            assert set(record) == {"path", "kind", "text"}
            assert record["path"].isprintable()
            assert record["kind"].isprintable()
            assert record["text"].isprintable()
        missing = missing_keys(config)
        assert isinstance(missing, list)
        assert all(isinstance(name, str) and name.isprintable() for name in missing)

    monkeypatch.setattr(
        config_pull,
        "provider_file",
        lambda name: (_ for _ in ()).throw(AssertionError("provider_file should not be called")),
    )
    assert missing_keys({"providers": {"p": {"api_key": "@keys/../secret.key"}}}) == []
    assert missing_keys({"providers": {"p": {"api_key": "@keys/invalid name.key"}}}) == []


def test_no_subprocess_is_started(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("no subprocess may be started")

    monkeypatch.setattr(subprocess, "run", fail)
    monkeypatch.setattr(subprocess, "Popen", fail)
    monkeypatch.setattr(os, "system", fail)

    new = {
        "providers": {"p": {"api_key_ref": "command:printf provider-secret"}},
        "credentials": {"c": {"api_key_ref": "command:printf credential-secret"}},
        "notifications": {
            "targets": [
                {
                    "type": "slack",
                    "url": "command:printf url-secret",
                    "token": "command:printf token-secret",
                }
            ]
        },
    }
    current = {"providers": {"p": {"api_key": "literal-secret"}}}

    assert build_config(new, current)["providers"] == new["providers"]
    assert changes_to_confirm(new, current)
    assert missing_keys(new) == []


_ADDRESS_FIELDS = ("base_url", "decision_url", "models_endpoint")


def _address_changes(field, new_value, current_value=None):
    current = {}
    if current_value is not None:
        current = {"providers": {"p": {field: current_value}}}
    new = {"providers": {"p": {field: new_value}}}
    return changes_to_confirm(new, current)


def test_provider_address_password_is_hidden_in_records():
    for field in _ADDRESS_FIELDS:
        secret = f"secret-pass-{field}"
        address = f"https://alice:{secret}@api.example:8443/v1/chat"
        changes = _address_changes(field, address)
        assert len(changes) == 1
        record = changes[0]
        assert record["path"] == f"providers.p.{field}"
        assert record["text"] == f"{field}: https://***@api.example:8443/v1/chat"
        text = _all_texts(changes)
        assert secret not in text
        assert "alice" not in text
        assert "api.example:8443/v1/chat" in text
        built = build_config({"providers": {"p": {field: address}}}, {})
        assert built["providers"]["p"][field] == address


def test_provider_address_query_and_fragment_values_are_hidden_in_records():
    for field in _ADDRESS_FIELDS:
        query_secret = f"query-secret-{field}"
        fragment_secret = f"fragment-secret-{field}"
        address = (
            f"https://api.example/v1/models?key={query_secret}&mode=fast"
            f"#{fragment_secret}"
        )
        changes = _address_changes(field, address)
        assert len(changes) == 1
        record = changes[0]
        assert record["text"] == (
            f"{field}: https://api.example/v1/models?key=***&mode=***#***"
        )
        text = _all_texts(changes)
        assert query_secret not in text
        assert fragment_secret not in text


def test_provider_address_changed_only_in_hidden_part_is_still_listed():
    for field in _ADDRESS_FIELDS:
        old_secret = f"old-query-secret-{field}"
        new_secret = f"new-query-secret-{field}"
        changes = _address_changes(
            field,
            f"https://api.example/v1?key={new_secret}",
            f"https://api.example/v1?key={old_secret}",
        )
        assert len(changes) == 1
        record = changes[0]
        assert record["text"] == (
            f"{field} changed from https://api.example/v1?key=*** "
            "to https://api.example/v1?key=***"
        )
        text = _all_texts(changes)
        assert old_secret not in text
        assert new_secret not in text

        old_password = f"old-password-{field}"
        new_password = f"new-password-{field}"
        password_changes = _address_changes(
            field,
            f"https://user:{new_password}@api.example/v1",
            f"https://user:{old_password}@api.example/v1",
        )
        assert len(password_changes) == 1
        assert password_changes[0]["text"] == (
            f"{field} changed from https://***@api.example/v1 "
            "to https://***@api.example/v1"
        )
        password_text = _all_texts(password_changes)
        assert old_password not in password_text
        assert new_password not in password_text


def test_provider_address_malformed_value_hides_after_at_or_query():
    for field in _ADDRESS_FIELDS:
        query_secret = f"malformed-query-secret-{field}"
        query_changes = _address_changes(
            field,
            f"not an address?key={query_secret}@more",
        )
        assert len(query_changes) == 1
        assert query_changes[0]["text"] == f"{field}: not an address?***"
        assert query_secret not in _all_texts(query_changes)

        at_secret = f"malformed-at-secret-{field}"
        at_changes = _address_changes(field, f"not an address@{at_secret}?x=1")
        assert len(at_changes) == 1
        assert at_changes[0]["text"] == f"{field}: not an address@***"
        assert at_secret not in _all_texts(at_changes)

        credential_secret = f"malformed-credential-secret-{field}"
        credential_changes = _address_changes(
            field,
            f"https://user:{credential_secret}@",
        )
        assert len(credential_changes) == 1
        assert credential_secret not in _all_texts(credential_changes)
        assert "***" in credential_changes[0]["text"]


def test_provider_plain_address_is_shown_unchanged():
    for field in _ADDRESS_FIELDS:
        address = "https://plain.example:8443/v1/models"
        changes = _address_changes(field, address)
        assert changes == [
            {
                "path": f"providers.p.{field}",
                "kind": "provider",
                "text": f"{field}: {address}",
            }
        ]


def test_build_config_keeps_stored_literal_key_when_env_is_unset(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    document = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key_ref": "env:NVIDIA_API_KEY",
            }
        }
    }
    current = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key": "nvapi-local-secret",
                "api_key_ref": "env:NVIDIA_API_KEY",
            }
        }
    }
    before_document = copy.deepcopy(document)
    before_current = copy.deepcopy(current)

    result = build_config(document, current)

    assert result["providers"]["nvidia"]["api_key"] == "nvapi-local-secret"
    assert result["providers"]["nvidia"]["api_key_ref"] == "env:NVIDIA_API_KEY"
    assert document == before_document
    assert current == before_current
    assert missing_keys(result) == []
    assert changes_to_confirm(result, current) == []
    assert "nvapi-local-secret" not in _all_texts(changes_to_confirm(result, current))
    assert build_config(document, result) == result


def test_build_config_keeps_stored_key_in_key_file(monkeypatch, tmp_path):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    key_path = tmp_path / "nvidia.key"
    key_path.write_text("encrypted", encoding="utf-8")
    monkeypatch.setattr(config_pull, "provider_file", lambda name: tmp_path / f"{name}.key")
    document = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key_env": "NVIDIA_API_KEY",
            }
        }
    }
    current = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key": "@keys/nvidia.key",
            }
        }
    }

    result = build_config(document, current)

    assert result["providers"]["nvidia"]["api_key"] == "@keys/nvidia.key"
    assert missing_keys(result) == []


def test_build_config_does_not_keep_key_for_another_base_url(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    document = {
        "providers": {
            "nvidia": {
                "base_url": "https://other.example/v1",
                "api_key_ref": "env:NVIDIA_API_KEY",
            }
        }
    }
    current = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key": "nvapi-local-secret",
            }
        }
    }

    result = build_config(document, current)

    assert "api_key" not in result["providers"]["nvidia"]
    assert result["providers"]["nvidia"]["base_url"] == "https://other.example/v1"
    assert missing_keys(result) == ["NVIDIA_API_KEY"]


def test_build_config_does_not_keep_key_for_command_source(monkeypatch):
    document = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key_ref": "command:pass show nvidia",
            }
        }
    }
    current = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key": "nvapi-local-secret",
            }
        }
    }

    result = build_config(document, current)

    assert "api_key" not in result["providers"]["nvidia"]
    assert result["providers"]["nvidia"]["api_key_ref"] == "command:pass show nvidia"


def test_build_config_does_not_keep_key_when_env_is_set(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "env-value")
    document = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key_ref": "env:NVIDIA_API_KEY",
            }
        }
    }
    current = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key": "nvapi-local-secret",
            }
        }
    }

    result = build_config(document, current)

    assert "api_key" not in result["providers"]["nvidia"]


def test_build_config_keeps_key_when_pulled_provider_names_no_key_source():
    document = {
        "providers": {
            "nvidia": {"base_url": "https://integrate.api.nvidia.com/v1"},
        }
    }
    current = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key": "nvapi-local-secret",
            }
        }
    }

    result = build_config(document, current)

    assert result["providers"]["nvidia"]["api_key"] == "nvapi-local-secret"
    assert build_config(document, result) == result


def test_missing_keys_ignores_variable_when_provider_has_stored_key(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    monkeypatch.delenv("OTHER_PROVIDER_KEY", raising=False)
    without_key = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key_ref": "env:NVIDIA_API_KEY",
            },
            "other": {"api_key_env": "OTHER_PROVIDER_KEY"},
        }
    }
    with_key = {
        "providers": {
            "nvidia": {
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key": "nvapi-local-secret",
                "api_key_ref": "env:NVIDIA_API_KEY",
            },
            "other": {
                "api_key": "other-local-secret",
                "api_key_env": "OTHER_PROVIDER_KEY",
            },
        }
    }

    assert missing_keys(without_key) == ["NVIDIA_API_KEY", "OTHER_PROVIDER_KEY"]
    assert missing_keys(with_key) == []
