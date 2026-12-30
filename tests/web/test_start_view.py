"""Tests for the read-only getting-started page view."""

from __future__ import annotations

import json
import os
import subprocess
import time

import pytest
import yaml

from snodo.cli.commands.init_cmd import CONSENT_WARNING
from snodo.start.memory import StartMemory, config_fingerprint, save_start
from snodo.start.starters import read_starter_protocol
from snodo.web.start_view import build_start_view


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Give each test its own snodo home, user home and git identity."""
    snodo_home = tmp_path / "snodo-home"
    user_home = tmp_path / "user-home"
    user_home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(snodo_home))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user_home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(user_home / ".gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for variable in (
        "CODEX_HOME",
        "CLAUDE_CONFIG_DIR",
        "COPILOT_HOME",
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
        "EMAIL",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "NVIDIA_API_KEY",
        "GEMINI_API_KEY",
        "CLOUDFLARE_API_KEY",
        "DEEPSEEK_API_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)
    return user_home, snodo_home


def run_git(cwd, *args, check=True):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )


def make_repo(path, *, commit=True, name="Private Person", email="private@example.com"):
    path.mkdir(parents=True, exist_ok=True)
    run_git(path, "init", "-b", "main")
    run_git(path, "config", "user.name", name)
    run_git(path, "config", "user.email", email)
    if commit:
        (path / "README.md").write_text("# Test\n", encoding="utf-8")
        run_git(path, "add", "-A")
        run_git(path, "commit", "-m", "Initial commit")
    return path


def write_config(home, data):
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.yml").write_text(yaml.safe_dump(data), encoding="utf-8")


def write_house_rules(project):
    snodo_dir = project / ".snodo"
    snodo_dir.mkdir(exist_ok=True)
    (snodo_dir / "protocol.yml").write_text(
        read_starter_protocol(), encoding="utf-8"
    )
    (snodo_dir / "state.json").write_text(
        json.dumps({"current_mode": "producer"}), encoding="utf-8"
    )


def step(view, step_id):
    return next(item for item in view["steps"] if item["id"] == step_id)


def test_empty_home_is_empty_and_writes_nothing(env):
    user_home, snodo_home = env

    view = build_start_view()

    assert [item["id"] for item in view["steps"]] == [
        "model_access",
        "models",
        "project",
        "house_rules",
        "your_agent",
        "watch",
    ]
    assert all(
        set(item) == {"id", "title", "done", "fact", "missing", "commands"}
        for item in view["steps"]
    )
    assert not any(item["done"] for item in view["steps"])
    assert view["current"] == "model_access"

    access = view["access"]
    assert [item["name"] for item in access["free"]] == ["nvidia", "openrouter"]
    assert [item["label"] for item in access["free"]] == ["NVIDIA", "OpenRouter"]
    for item in access["free"]:
        assert set(item) == {"name", "label", "key_url", "limits"}
        assert item["key_url"].startswith("https://")
        assert item["limits"]
    assert access["other"] == ["anthropic", "deepseek", "google", "openai"]
    assert access["stored"] == []

    assert [role["role"] for role in view["models"]["roles"]] == [
        "coder",
        "validator",
        "classifier",
        "recon",
    ]
    assert [role["label"] for role in view["models"]["roles"]] == [
        "Writes the code",
        "Checks the work",
        "Sorts the work",
        "Looks around the code",
    ]
    assert view["models"]["answered_before"] is False
    assert view["models"]["chosen"] is False

    assert [item["id"] for item in view["starters"]] == ["dotgap", "mdtrail"]
    for item in view["starters"]:
        assert set(item) == {"id", "summary", "folder"}
        assert item["folder"] == str(user_home / item["id"])

    assert view["project"] is None
    assert view["rules"] is None
    assert view["agents"] == []
    assert view["texts"] is None
    assert view["cloud"] == {"on": False, "declined": False}
    assert not snodo_home.exists()
    assert json.loads(json.dumps(view)) == view


def test_stored_key_appears_by_provider_name_only(env):
    _user_home, snodo_home = env
    secret = "sk-planted-secret-key-1234567890"
    write_config(
        snodo_home,
        {
            "model": "gpt-4o",
            "providers": {"openai": {"api_key": secret}},
            "llm": {
                "coder": {"model": "gpt-4o"},
                "validator": {"model": "gpt-4o-mini"},
            },
        },
    )

    view = build_start_view()

    assert view["access"]["stored"] == ["openai"]
    assert step(view, "model_access")["done"] is True
    assert view["current"] == "models"
    roles = {role["role"]: role["model"] for role in view["models"]["roles"]}
    assert roles["coder"] == "gpt-4o"
    assert roles["validator"] == "gpt-4o-mini"
    assert roles["classifier"] == "gpt-4o"
    assert roles["recon"] == "gpt-4o"
    assert secret not in json.dumps(view)


def test_models_chosen_tells_whether_the_config_names_a_model(env, tmp_path):
    _user_home, snodo_home = env

    no_file = snodo_home / "no-file"
    assert build_start_view(no_file)["models"]["chosen"] is False

    provider_only = snodo_home / "provider-only"
    write_config(provider_only, {"providers": {"nvidia": {"api_key": "nvapi-x"}}})
    assert build_start_view(provider_only)["models"]["chosen"] is False

    default_model = snodo_home / "default-model"
    write_config(default_model, {"model": "openai/gpt-4o"})
    assert build_start_view(default_model)["models"]["chosen"] is True

    role_model = snodo_home / "role-model"
    write_config(role_model, {"llm": {"validator": {"model": "openai/gpt-4o"}}})
    assert build_start_view(role_model)["models"]["chosen"] is True

    broken = snodo_home / "broken"
    broken.mkdir(parents=True)
    (broken / "config.yml").write_text("providers: [\n", encoding="utf-8")
    assert build_start_view(broken)["models"]["chosen"] is True


def test_models_answered_before_for_current_config(env):
    _user_home, snodo_home = env
    write_config(
        snodo_home,
        {
            "model": "gpt-4o",
            "providers": {"openai": {"api_key": "sk-test-secret"}},
            "llm": {
                "coder": {"model": "gpt-4o"},
                "validator": {"model": "gpt-4o-mini"},
            },
        },
    )
    save_start(
        StartMemory(
            models_checked_at=time.time(),
            models_fingerprint=config_fingerprint(snodo_home),
        )
    )

    assert build_start_view()["models"]["answered_before"] is True

    write_config(
        snodo_home,
        {
            "model": "gpt-4o-mini",
            "providers": {"openai": {"api_key": "sk-test-secret"}},
            "llm": {
                "coder": {"model": "gpt-4o-mini"},
                "validator": {"model": "gpt-4o"},
            },
        },
    )

    assert build_start_view()["models"]["answered_before"] is False


def test_chosen_starter_with_house_rules(env, tmp_path):
    _user_home, snodo_home = env
    project = make_repo(tmp_path / "project")
    write_house_rules(project)
    save_start(
        StartMemory(project=str(project), starter="dotgap"),
        snodo_home,
    )

    view = build_start_view()

    assert view["project"]["path"] == str(project)
    assert view["project"]["starter"] == "dotgap"
    assert all(check["ok"] for check in view["project"]["checks"])
    assert all(
        set(check) == {"sentence", "ok", "commands"}
        for check in view["project"]["checks"]
    )
    assert step(view, "project")["done"] is True
    assert step(view, "house_rules")["done"] is True

    rules = view["rules"]
    assert rules["test_command"] == "python3 -m unittest"
    assert rules["test_command_editable"] is False
    assert rules["trust_warning"] == CONSENT_WARNING
    assert rules["set_up"] is True

    texts = view["texts"]
    assert texts is not None
    assert "guide" in texts["first"].lower()
    assert texts["second"] is not None
    assert "goes against" in texts["second"].lower()
    assert view["agents"] == []


def test_project_of_own_without_a_commit(env, tmp_path):
    _user_home, snodo_home = env
    repo = make_repo(tmp_path / "my-app", commit=False)
    save_start(StartMemory(project=str(repo)), snodo_home)

    view = build_start_view()

    assert view["project"]["path"] == str(repo)
    assert view["project"]["starter"] is None
    checks = view["project"]["checks"]
    missing_commit = next(
        check for check in checks if "no commits" in check["sentence"]
    )
    assert missing_commit["ok"] is False
    assert missing_commit["commands"]
    assert any(
        "no commits" in sentence
        for sentence in step(view, "project")["missing"]
    )

    rules = view["rules"]
    assert rules["test_command"] is None
    assert rules["test_command_editable"] is True
    assert rules["set_up"] is False

    texts = view["texts"]
    assert texts is not None
    assert "<what you want>" in texts["first"]
    assert texts["second"] is None


def test_agents_of_each_kind(env, tmp_path):
    user_home, snodo_home = env
    project = make_repo(tmp_path / "project")
    write_house_rules(project)
    save_start(StartMemory(project=str(project)), snodo_home)

    (user_home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "snodo-project-producer": {
                        "command": "snodo",
                        "args": [
                            "serve",
                            "--protocol",
                            str(project / ".snodo" / "protocol.yml"),
                            "--mode",
                            "producer",
                        ],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    (user_home / ".cursor").mkdir()
    (user_home / ".cursor" / "mcp.json").write_text(
        json.dumps({"mcpServers": {}}), encoding="utf-8"
    )
    (user_home / ".codex").mkdir()
    (user_home / ".codex" / "config.toml").write_bytes(b"broken = [")

    view = build_start_view()

    agents = {agent["name"]: agent for agent in view["agents"]}
    assert agents["Claude Code"]["state"] == "connected"
    assert agents["Cursor"]["state"] == "new"
    assert agents["Codex / ChatGPT desktop"]["state"] == "unreadable"
    assert all(
        set(agent) == {"name", "state", "start_command"}
        for agent in view["agents"]
    )
    assert step(view, "your_agent")["done"] is True


def test_unreadable_config_leaves_the_other_parts_intact(env, tmp_path):
    _user_home, snodo_home = env
    snodo_home.mkdir(parents=True)
    (snodo_home / "config.yml").write_text("providers: [\n", encoding="utf-8")
    project = make_repo(tmp_path / "project")
    write_house_rules(project)
    save_start(
        StartMemory(
            project=str(project),
            starter="mdtrail",
            cloud_offer_declined=True,
        ),
        snodo_home,
    )

    view = build_start_view()

    assert len(view["steps"]) == 6
    assert view["current"] is not None
    assert [item["name"] for item in view["access"]["free"]] == [
        "nvidia",
        "openrouter",
    ]
    assert view["access"]["other"] == ["anthropic", "deepseek", "google", "openai"]
    assert view["access"]["stored"] == []
    assert view["models"]["roles"] == []
    assert view["models"]["answered_before"] is False
    assert [item["id"] for item in view["starters"]] == ["dotgap", "mdtrail"]
    assert view["project"]["path"] == str(project)
    assert view["project"]["starter"] == "mdtrail"
    assert view["project"]["checks"]
    assert view["rules"]["test_command"] == "python3 -m unittest"
    assert view["rules"]["set_up"] is True
    assert view["texts"] is not None
    assert view["texts"]["first"]
    assert view["texts"]["second"] is not None
    assert view["cloud"] == {"on": False, "declined": True}


def test_planted_key_email_and_token_appear_nowhere(env, tmp_path):
    user_home, snodo_home = env
    secret = "sk-super-secret-planted-key-998877"
    token = "oauth-super-secret-token-665544"
    name = "Private Person"
    email = "private.person@example.com"

    write_config(
        snodo_home,
        {
            "model": "gpt-4o",
            "providers": {"openai": {"api_key": secret}},
            "llm": {
                "coder": {"model": "gpt-4o"},
                "validator": {"model": "gpt-4o-mini"},
            },
            "cloud": {"sync_enabled": True},
        },
    )
    (snodo_home / "cloud_oauth.json").write_text(
        json.dumps(
            {
                "client_id": "client-id",
                "access_token": token,
                "refresh_token": None,
                "expires_at": time.time() + 3600,
            }
        ),
        encoding="utf-8",
    )
    project = make_repo(
        tmp_path / "project",
        name=name,
        email=email,
    )
    write_house_rules(project)
    save_start(
        StartMemory(project=str(project), starter="dotgap"),
        snodo_home,
    )
    (user_home / ".cursor").mkdir()
    (user_home / ".cursor" / "mcp.json").write_text(
        json.dumps({"mcpServers": {}, "email": email}),
        encoding="utf-8",
    )

    view = build_start_view()
    rendered = json.dumps(view, default=str)

    assert view["cloud"]["on"] is True
    for planted in (secret, token, name, email):
        assert planted not in rendered
