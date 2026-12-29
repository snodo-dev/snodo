import json
import subprocess
import time

import pytest
import yaml

from snodo.start.memory import (
    StartMemory,
    config_fingerprint,
    load_start,
    save_start,
    start_path,
)
from snodo.start.steps import STEP_TITLES, get_steps, next_step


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
    steps = get_steps()

    assert [(item.id, item.title) for item in steps] == list(STEP_TITLES)
    assert [item.id for item in steps] == [
        "model_access",
        "models",
        "project",
        "house_rules",
        "first_task",
        "what_happened",
    ]
    assert not any(item.done for item in steps)
    assert step(steps, "model_access").missing
    assert step(steps, "models").missing
    assert next_step(steps).id == "model_access"
    assert not list(env.glob("start.json"))


def test_sign_in_without_config(env):
    write_cloud_sign_in(env)

    steps = get_steps()

    assert step(steps, "model_access").done is True
    assert step(steps, "models").done is False
    assert next_step(steps).id == "models"


def test_own_key_without_cloud(env):
    write_config(env)

    steps = get_steps()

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

    steps = get_steps()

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
    assert step(get_steps(), "models").done is True

    write_config(env, coder="gpt-4o-mini", validator="gpt-4o")

    steps = get_steps()
    models = step(steps, "models")
    assert models.done is False
    assert any("changed" in sentence for sentence in models.missing)
    assert "snodo models --check" in models.commands


def test_project_without_a_commit(env):
    repo = make_repo(env.parent / "no-commit", commit=False)
    save_start(StartMemory(project=str(repo)))

    steps = get_steps()
    project = step(steps, "project")

    assert project.done is False
    assert project.fact == str(repo)
    assert any("no commits" in sentence for sentence in project.missing)
    assert any(command.startswith("git ") for command in project.commands)


def test_project_without_house_rules(env):
    repo = make_repo(env.parent / "no-rules")
    save_start(StartMemory(project=str(repo)))

    steps = get_steps()
    rules = step(steps, "house_rules")
    assert rules.done is False
    assert any("protocol.yml" in sentence for sentence in rules.missing)

    write_house_rules(repo)
    assert step(get_steps(), "house_rules").done is True


def test_protocol_is_not_enough_without_local_setup(env):
    repo = make_repo(env.parent / "cloned")
    snodo_dir = repo / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text("protocol_id: solo\n", encoding="utf-8")
    save_start(StartMemory(project=str(repo)))

    rules = step(get_steps(), "house_rules")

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

    rules = step(get_steps(), "house_rules")

    assert rules.done is True
    assert rules.fact == str(repo / ".snodo" / "protocol.yml")


def test_running_first_task_then_ended(env):
    repo = make_repo(env.parent / "project")
    write_config(env)
    write_house_rules(repo)
    save_start(
        StartMemory(
            project=str(repo),
            job="j_abc123",
            models_checked_at=time.time(),
            models_fingerprint=config_fingerprint(),
        )
    )
    write_job_state(repo, "j_abc123", {"status": "running", "completed_at": None})

    running = get_steps()
    assert [item.done for item in running] == [True, True, True, True, False, False]
    assert next_step(running).id == "first_task"
    assert any("not ended" in sentence for sentence in step(running, "first_task").missing)

    write_job_state(
        repo,
        "j_abc123",
        {"status": "completed", "exit_code": 0, "completed_at": time.time()},
    )
    ended = get_steps()
    assert all(item.done for item in ended)
    assert next_step(ended) is None
    assert "j_abc123" in step(ended, "first_task").fact


def test_broken_start_json_reads_as_empty(env):
    env.mkdir(parents=True)
    start_path().write_text("{not json", encoding="utf-8")

    assert load_start() == StartMemory()
    steps = get_steps()
    assert step(steps, "project").done is False
    assert step(steps, "models").done is False
    assert step(steps, "first_task").done is False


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
        job="j_abc123",
        models_checked_at=time.time(),
        models_fingerprint=config_fingerprint(),
    )
    save_start(memory)
    write_job_state(repo, "j_abc123", {"status": "completed", "completed_at": time.time()})

    result = repr(get_steps())
    saved = start_path().read_text(encoding="utf-8")
    for secret in (secret_key, cloud_token, person_name, person_email):
        assert secret not in result
        assert secret not in saved


def test_memory_round_trip_and_atomic_write_leaves_no_temporary(env):
    memory = StartMemory(
        project="/tmp/my-project",
        starter="mdtrail",
        job="j_abc123",
        models_checked_at=123.5,
        models_fingerprint="abc123",
    )
    save_start(memory)

    assert load_start() == memory
    assert [path.name for path in env.iterdir()] == ["start.json"]


def test_broken_start_json_keeps_real_state_visible(env):
    env.mkdir(parents=True)
    write_cloud_sign_in(env)
    start_path().write_text("[]", encoding="utf-8")

    steps = get_steps()

    assert step(steps, "model_access").done is True
    assert step(steps, "project").done is False
    assert next_step(steps).id == "models"
