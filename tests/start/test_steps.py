import json
import subprocess
import time

import pytest
import yaml

from snodo.start import steps as start_steps
from snodo.start.memory import (
    StartMemory,
    config_fingerprint,
    load_start,
    save_start,
    start_path,
)
from snodo.start.steps import STEP_TITLES, next_step, read_steps


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Give each test its own snodo home and git identity."""
    home = tmp_path / "snodo-home"
    monkeypatch.setenv("SNODO_HOME", str(home))
    fake_home = tmp_path / "user-home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(fake_home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(fake_home / ".gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for variable in (
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
        "EMAIL",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "GEMINI_API_KEY",
        "CLOUDFLARE_API_KEY",
        "DEEPSEEK_API_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)
    return home


def run_git(cwd, *args):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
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


def write_config(home, *, secret="sk-test-secret-1234567890", coder="gpt-4o", validator="gpt-4o-mini"):
    home.mkdir(parents=True, exist_ok=True)
    data = {
        "model": coder,
        "providers": {"openai": {"api_key": secret}},
        "llm": {
            "coder": {"model": coder},
            "validator": {"model": validator},
        },
    }
    (home / "config.yml").write_text(yaml.safe_dump(data), encoding="utf-8")


def write_model_config(home, *, coder, validator, providers):
    home.mkdir(parents=True, exist_ok=True)
    data = {
        "model": coder,
        "providers": providers,
        "llm": {
            "coder": {"model": coder},
            "validator": {"model": validator},
        },
    }
    (home / "config.yml").write_text(yaml.safe_dump(data), encoding="utf-8")


def remember_model_check():
    save_start(
        StartMemory(
            models_checked_at=time.time(),
            models_fingerprint=config_fingerprint(),
        )
    )


def write_cloud_sign_in(home, token="cloud-secret-token"):
    home.mkdir(parents=True, exist_ok=True)
    (home / "cloud_oauth.json").write_text(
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


def write_house_rules(project):
    snodo_dir = project / ".snodo"
    snodo_dir.mkdir(exist_ok=True)
    (snodo_dir / "protocol.yml").write_text("protocol_id: solo\n", encoding="utf-8")
    (snodo_dir / "state.json").write_text(
        json.dumps({"current_mode": "producer"}), encoding="utf-8"
    )


def write_job_state(project, job_id, state):
    job_dir = project / ".snodo" / "jobs" / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")


def step(steps, step_id):
    return next(item for item in steps if item.id == step_id)


def test_empty_computer(env):
    steps = read_steps()

    assert [(item.id, item.title) for item in steps] == list(STEP_TITLES)
    assert [item.id for item in steps] == [
        "model_access",
        "models",
        "project",
        "house_rules",
        "your_agent",
        "watch",
    ]
    assert not any(item.done for item in steps)
    assert step(steps, "model_access").missing
    assert step(steps, "models").missing
    assert next_step(steps).id == "model_access"
    assert not list(env.glob("start.json"))


def test_sign_in_without_a_cloud_model_does_not_complete_model_access(env):
    write_cloud_sign_in(env)

    steps = read_steps()

    access = step(steps, "model_access")
    assert access.done is False
    assert access.missing == ("No model access is set up yet.",)
    assert step(steps, "models").done is False
    assert next_step(steps).id == "model_access"


def test_sign_in_with_a_cloud_model_completes_model_access(env):
    write_cloud_sign_in(env)
    write_model_config(
        env,
        coder="snodo-cloud/gpt-6-luna",
        validator="snodo-cloud/gpt-6-luna",
        providers={},
    )

    steps = read_steps()

    access = step(steps, "model_access")
    assert access.done is True
    assert access.fact == "Signed in to snodo cloud."
    assert step(steps, "models").done is False
    assert next_step(steps).id == "models"


def test_sign_in_with_another_model_and_no_key_does_not_complete_model_access(env):
    write_cloud_sign_in(env)
    write_model_config(
        env,
        coder="gpt-4o",
        validator="gpt-4o-mini",
        providers={},
    )

    steps = read_steps()

    assert step(steps, "model_access").done is False
    assert next_step(steps).id == "model_access"


def test_cloud_model_without_sign_in_or_key_does_not_complete_model_access(env):
    write_model_config(
        env,
        coder="snodo-cloud/gpt-6-luna",
        validator="snodo-cloud/gpt-6-luna",
        providers={},
    )

    steps = read_steps()

    assert step(steps, "model_access").done is False
    assert next_step(steps).id == "model_access"


def test_own_key_without_cloud(env):
    write_config(env)

    steps = read_steps()

    assert step(steps, "model_access").done is True
    assert step(steps, "models").done is False
    assert next_step(steps).id == "models"
    assert not (env / "cloud_oauth.json").exists()


def test_models_that_answered(env):
    write_config(env)
    save_start(
        StartMemory(
            models_checked_at=time.time(),
            models_fingerprint=config_fingerprint(),
        )
    )

    steps = read_steps()

    assert step(steps, "model_access").done is True
    assert step(steps, "models").done is True
    assert "gpt-4o" in step(steps, "models").fact
    assert next_step(steps).id == "project"


def test_config_changed_after_models_answered(env):
    write_config(env)
    save_start(
        StartMemory(
            models_checked_at=time.time(),
            models_fingerprint=config_fingerprint(),
        )
    )
    assert step(read_steps(), "models").done is True

    write_config(env, coder="gpt-4o-mini", validator="gpt-4o")

    steps = read_steps()
    models = step(steps, "models")
    assert models.done is False
    assert any("changed" in sentence for sentence in models.missing)
    assert "snodo models --check" in models.commands


def test_project_without_a_commit(env):
    repo = make_repo(env.parent / "no-commit", commit=False)
    save_start(StartMemory(project=str(repo)))

    steps = read_steps()
    project = step(steps, "project")

    assert project.done is False
    assert project.fact == str(repo)
    assert any("no commits" in sentence for sentence in project.missing)
    assert any(command.startswith("git ") for command in project.commands)


def test_project_without_house_rules(env):
    repo = make_repo(env.parent / "no-rules")
    save_start(StartMemory(project=str(repo)))

    steps = read_steps()
    rules = step(steps, "house_rules")
    assert rules.done is False
    assert any("protocol.yml" in sentence for sentence in rules.missing)

    write_house_rules(repo)
    assert step(read_steps(), "house_rules").done is True


def test_protocol_is_not_enough_without_local_setup(env):
    repo = make_repo(env.parent / "cloned")
    snodo_dir = repo / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text("protocol_id: solo\n", encoding="utf-8")
    save_start(StartMemory(project=str(repo)))

    rules = step(read_steps(), "house_rules")

    assert rules.done is False
    assert any(
        "own house rules" in sentence and "trust question" in sentence
        for sentence in rules.missing
    )
    assert rules.commands == ("snodo start",)


def test_local_setup_is_still_enough_without_a_trust_answer(env):
    repo = make_repo(env.parent / "set-up-here")
    write_house_rules(repo)
    save_start(StartMemory(project=str(repo)))

    rules = step(read_steps(), "house_rules")

    assert rules.done is True
    assert rules.fact == str(repo / ".snodo" / "protocol.yml")


def write_agent_entry(user_home, project):
    (user_home / ".claude").mkdir(exist_ok=True)
    data = {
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
    (user_home / ".claude.json").write_text(json.dumps(data), encoding="utf-8")


def test_your_agent_is_done_when_an_agent_has_an_entry(env):
    repo = make_repo(env.parent / "project")
    write_house_rules(repo)
    save_start(StartMemory(project=str(repo)))

    before = step(read_steps(), "your_agent")
    assert before.done is False
    assert any("agent" in sentence for sentence in before.missing)

    write_agent_entry(env.parent / "user-home", repo)
    after = step(read_steps(), "your_agent")
    assert after.done is True
    assert "Claude Code" in after.fact


def test_watch_is_done_when_the_project_has_a_job_or_a_task(env):
    repo = make_repo(env.parent / "project")
    write_house_rules(repo)
    save_start(StartMemory(project=str(repo)))

    assert step(read_steps(), "watch").done is False
    write_job_state(repo, "j_abc123", {"status": "running"})
    assert step(read_steps(), "watch").done is True

    other = make_repo(env.parent / "other")
    write_house_rules(other)
    task_dir = other / ".snodo" / "tasks" / "task_demo"
    task_dir.mkdir(parents=True)
    (task_dir / "state.json").write_text('{"status": "completed"}', encoding="utf-8")
    save_start(StartMemory(project=str(other)))
    assert step(read_steps(), "watch").done is True


def test_broken_start_json_reads_as_empty(env):
    env.mkdir(parents=True)
    start_path().write_text("{not json", encoding="utf-8")

    assert load_start() == StartMemory()
    steps = read_steps()
    assert step(steps, "project").done is False
    assert step(steps, "models").done is False
    assert step(steps, "your_agent").done is False
    assert step(steps, "watch").done is False


def test_no_secret_appears_in_result_or_start_json(env):
    secret_key = "sk-super-secret-key-998877"
    cloud_token = "oauth-super-secret-token-665544"
    person_name = "Private Person"
    person_email = "private.person@example.com"
    write_config(env, secret=secret_key)
    write_cloud_sign_in(env, token=cloud_token)
    repo = make_repo(env.parent / "secret-repo", name=person_name, email=person_email)
    write_house_rules(repo)
    memory = StartMemory(
        project=str(repo),
        starter="dotgap",
        models_checked_at=time.time(),
        models_fingerprint=config_fingerprint(),
    )
    save_start(memory)
    write_job_state(repo, "j_abc123", {"status": "completed", "completed_at": time.time()})

    result = repr(read_steps())
    saved = start_path().read_text(encoding="utf-8")
    for secret in (secret_key, cloud_token, person_name, person_email):
        assert secret not in result
        assert secret not in saved


def test_memory_round_trip_and_atomic_write_leaves_no_temporary(env):
    memory = StartMemory(
        project="/tmp/my-project",
        starter="mdtrail",
        models_checked_at=123.5,
        models_fingerprint="abc123",
    )
    save_start(memory)

    assert load_start() == memory
    assert [path.name for path in env.iterdir()] == ["start.json"]


def test_broken_start_json_keeps_real_state_visible(env):
    env.mkdir(parents=True)
    write_cloud_sign_in(env)
    write_model_config(
        env,
        coder="snodo-cloud/gpt-6-luna",
        validator="snodo-cloud/gpt-6-luna",
        providers={},
    )
    start_path().write_text("[]", encoding="utf-8")

    steps = read_steps()

    assert step(steps, "model_access").done is True
    assert step(steps, "project").done is False
    assert next_step(steps).id == "models"

LOCAL_PROVIDER = {
    "local": {
        "base_url": "http://localhost:11434/v1",
        "litellm_provider": "openai",
    }
}

LOGIN_CODERS = (
    "opencode-cli/openai/gpt-4o",
    "claude-cli/claude-sonnet-4-20250514",
    "codex-cli/gpt-5",
    "agy/gemini-2.5-pro",
)


@pytest.mark.parametrize("passed_check", [False, True])
def test_local_provider_with_own_base_url_needs_no_key(env, passed_check):
    write_model_config(
        env,
        coder="local/qwen2.5-coder:14b",
        validator="local/llama3.1:8b",
        providers=LOCAL_PROVIDER,
    )
    if passed_check:
        remember_model_check()

    steps = read_steps()
    access = step(steps, "model_access")
    models = step(steps, "models")

    assert access.done is True
    assert access.fact == "A model on your own server is set up."
    if passed_check:
        assert models.done is True
        assert not models.missing
        assert "local/qwen2.5-coder:14b" in models.fact
    else:
        assert models.done is False
        assert models.missing == ("The models have not answered a check yet.",)
        assert "snodo models --check" in models.commands


@pytest.mark.parametrize("coder", LOGIN_CODERS)
@pytest.mark.parametrize("passed_check", [False, True])
def test_coder_with_own_login_needs_no_key(env, coder, passed_check):
    write_model_config(env, coder=coder, validator=coder, providers={})
    if passed_check:
        remember_model_check()

    steps = read_steps()
    access = step(steps, "model_access")
    models = step(steps, "models")

    assert access.done is True
    assert access.fact == "Your coder signs in by itself."
    if passed_check:
        assert models.done is True
        assert not models.missing
        assert coder in models.fact
    else:
        assert models.done is False
        assert models.missing == ("The models have not answered a check yet.",)
        assert "snodo models --check" in models.commands


@pytest.mark.parametrize("passed_check", [False, True])
def test_coder_with_own_login_and_keyed_provider(env, passed_check):
    write_model_config(
        env,
        coder="claude-cli/claude-sonnet-4-20250514",
        validator="gpt-4o-mini",
        providers={"openai": {"api_key": "sk-test-secret-1234567890"}},
    )
    if passed_check:
        remember_model_check()

    steps = read_steps()
    access = step(steps, "model_access")
    models = step(steps, "models")

    assert access.done is True
    assert access.fact == "Your coder signs in by itself."
    if passed_check:
        assert models.done is True
        assert not models.missing
    else:
        assert models.done is False
        assert models.missing == ("The models have not answered a check yet.",)
        assert "snodo models --check" in models.commands


@pytest.mark.parametrize("passed_check", [False, True])
def test_provider_that_needs_a_key_without_one(env, passed_check):
    write_model_config(
        env,
        coder="gpt-4o",
        validator="gpt-4o-mini",
        providers={},
    )
    if passed_check:
        remember_model_check()

    steps = read_steps()
    access = step(steps, "model_access")
    models = step(steps, "models")

    if passed_check:
        assert access.done is True
        assert models.done is True
        assert not models.missing
    else:
        assert access.done is False
        assert "No model access is set up yet." in access.missing
        assert models.done is False
        assert any(
            "key for the coder model (openai) is missing" in sentence
            for sentence in models.missing
        )
        assert any(
            "key for the validator model (openai) is missing" in sentence
            for sentence in models.missing
        )
        assert "snodo config add openai <key>" in models.commands


def test_check_for_another_config_does_not_count_for_local_model(env):
    write_model_config(
        env,
        coder="local/qwen2.5-coder:14b",
        validator="local/llama3.1:8b",
        providers=LOCAL_PROVIDER,
    )
    remember_model_check()
    assert step(read_steps(), "models").done is True

    write_model_config(
        env,
        coder="local/other-model",
        validator="local/llama3.1:8b",
        providers=LOCAL_PROVIDER,
    )

    steps = read_steps()
    assert step(steps, "model_access").done is True
    models = step(steps, "models")
    assert models.done is False
    assert any("changed" in sentence for sentence in models.missing)
    assert not any("key" in sentence for sentence in models.missing)
    assert "snodo models --check" in models.commands


def test_check_for_another_config_does_not_count_for_keyed_provider(env):
    write_model_config(
        env,
        coder="gpt-4o",
        validator="gpt-4o-mini",
        providers={},
    )
    remember_model_check()

    write_model_config(
        env,
        coder="gpt-4o-mini",
        validator="gpt-4o",
        providers={},
    )

    steps = read_steps()
    models = step(steps, "models")
    assert models.done is False
    assert any("changed" in sentence for sentence in models.missing)
    assert any(
        "key for the coder model (openai) is missing" in sentence
        for sentence in models.missing
    )
    assert "snodo models --check" in models.commands


def test_existing_start_json_with_old_field_names_is_read(env):
    env.mkdir(parents=True)
    start_path().write_text(
        json.dumps(
            {
                "project_path": "/tmp/project",
                "starter_id": "dotgap",
                "job_id": "j_abc123",
                "models_checked_at": 123.5,
                "models_config_fingerprint": "abc123",
            }
        ),
        encoding="utf-8",
    )

    assert load_start() == StartMemory(
        project="/tmp/project",
        starter="dotgap",
        models_checked_at=123.5,
        models_fingerprint="abc123",
    )


def test_start_json_with_a_job_is_read_and_job_is_dropped_on_write(env):
    env.mkdir(parents=True)
    start_path().write_text(
        json.dumps(
            {
                "project": "/tmp/project",
                "starter": "dotgap",
                "job": "j_abc123",
                "job_id": "j_def456",
                "models_checked_at": 123.5,
                "models_fingerprint": "abc123",
            }
        ),
        encoding="utf-8",
    )

    loaded = load_start()

    assert loaded == StartMemory(
        project="/tmp/project",
        starter="dotgap",
        models_checked_at=123.5,
        models_fingerprint="abc123",
    )
    save_start(loaded)
    saved = json.loads(start_path().read_text(encoding="utf-8"))
    assert "job" not in saved
    assert "job_id" not in saved
    assert saved["project"] == "/tmp/project"


def test_start_keeps_trust_answer_starter_and_model_check(env):
    memory = StartMemory(
        project="/tmp/project",
        starter="mdtrail",
        models_checked_at=123.5,
        models_fingerprint="abc123",
        trusted_project="/tmp/project",
        trusted_fingerprint="def456",
    )
    save_start(memory)

    assert load_start() == memory


def test_trust_answer_for_another_project_does_not_count(env):
    memory = StartMemory(trusted_project=str(env / "other"))

    assert start_steps._trust_remembered_for(memory, env) is False


def test_invalid_config_step_names_the_first_finding(env):
    env.mkdir(parents=True, exist_ok=True)
    (env / "config.yml").write_text("not_a_key: 1\n", encoding="utf-8")

    models = step(read_steps(), "models")

    assert models.done is False
    sentence = next(
        item for item in models.missing if item.startswith("The config is not valid.")
    )
    assert "not_a_key" in sentence
    assert "Unknown configuration key." in sentence
    assert "Check the spelling and supported keys in the not_a_key section." in sentence
    assert "more finding" not in sentence


def test_invalid_config_step_counts_the_other_findings(env):
    env.mkdir(parents=True, exist_ok=True)
    (env / "config.yml").write_text(
        "alpha: 1\nbeta: 2\ngamma: 3\n", encoding="utf-8",
    )

    models = step(read_steps(), "models")

    assert models.done is False
    sentence = next(
        item for item in models.missing if item.startswith("The config is not valid.")
    )
    assert "alpha" in sentence
    assert "Unknown configuration key." in sentence
    assert "Check the spelling and supported keys in the alpha section." in sentence
    assert "2 more findings" in sentence
