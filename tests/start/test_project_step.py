import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from snodo.cli.commands.init_cmd import CONSENT_WARNING
from snodo.protocol_validation import validate_protocol
from snodo.start.memory import load_start
from snodo.start.steps import get_steps
from snodo.start.project_step import (
    HouseRulesResult,
    ProjectChoice,
    choose_own_project,
    choose_starter,
    describe_house_rules,
    set_up_house_rules,
)
from snodo.start.starters import read_starter_protocol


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
    ):
        monkeypatch.delenv(variable, raising=False)
    return home


def run_git(cwd, *args, check=True):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )


def configure_identity(name="Test Person", email="test@example.com"):
    run_git(".", "config", "--global", "user.name", name)
    run_git(".", "config", "--global", "user.email", email)


def make_repo(path, *, files=None):
    path.mkdir(parents=True, exist_ok=True)
    run_git(path, "init", "-b", "main")
    run_git(path, "config", "user.name", "Test Person")
    run_git(path, "config", "user.email", "test@example.com")
    (path / "README.md").write_text("# Test\n", encoding="utf-8")
    for name, content in (files or {}).items():
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    run_git(path, "add", "-A")
    run_git(path, "commit", "-m", "Initial commit")
    return path


def quality_command(protocol_path):
    data = yaml.safe_load(Path(protocol_path).read_text(encoding="utf-8"))
    quality = next(
        validator
        for validator in data["validators"]
        if validator["validator_id"] == "quality"
    )
    return quality["tooling"]["test_command"]


def test_starter_is_chosen_remembered_described_and_set_up(env, tmp_path):
    configure_identity()
    destination = tmp_path / "my-dotgap"
    cwd_before = Path.cwd()

    choice = choose_starter("dotgap", destination, home=env)

    assert isinstance(choice, ProjectChoice)
    assert choice.kind == "starter"
    assert choice.starter == "dotgap"
    assert choice.is_starter is True
    assert choice.path == str(destination.resolve())
    assert choice.ready is True
    assert all(check.ok for check in choice.checks)
    memory = load_start(env)
    assert memory.project == choice.path
    assert memory.starter == "dotgap"
    assert Path.cwd() == cwd_before

    rules = describe_house_rules(choice)
    assert rules.before_code == ("security", "architecture", "meta-spec")
    assert rules.after_code == ("quality", "acceptance")
    assert rules.test_command == "python -m unittest"
    assert rules.test_command_editable is False
    assert rules.agreement_policy == "unanimous"
    assert "merge" in rules.when_all_agree
    assert rules.trust_warning == CONSENT_WARNING

    declined = set_up_house_rules(choice, trusted=False, home=env)
    assert isinstance(declined, HouseRulesResult)
    assert declined.set_up is False
    assert declined.kept_existing is False
    assert declined.written_files == ()
    assert declined.commit is None
    assert "Nothing was written" in declined.sentence
    assert not (destination / ".snodo").exists()

    result = set_up_house_rules(choice, trusted=True, home=env)

    protocol_file = destination / ".snodo" / "protocol.yml"
    assert result.set_up is True
    assert result.kept_existing is False
    assert result.committed is True
    assert result.commit
    assert ".snodo/protocol.yml" in result.written_files
    assert result.left_alone == ()
    assert protocol_file.read_text(encoding="utf-8") == read_starter_protocol()
    assert validate_protocol(protocol_file) == []
    assert run_git(destination, "status", "--porcelain").stdout == ""
    assert Path.cwd() == cwd_before


def test_own_project_uses_detected_test_command(env, tmp_path):
    configure_identity()
    repo = make_repo(tmp_path / "own-project", files={"pyproject.toml": "[project]\nname='x'\n"})

    choice = choose_own_project(repo, home=env)
    assert choice.kind == "own"
    assert choice.starter is None
    assert choice.ready is True
    memory = load_start(env)
    assert memory.project == str(repo.resolve())
    assert memory.starter is None

    rules = describe_house_rules(choice)
    assert rules.test_command == "pytest"
    assert rules.test_command_editable is True
    assert rules.before_code == ("security", "architecture", "meta-spec")
    assert rules.after_code == ("quality", "acceptance")

    result = set_up_house_rules(choice, trusted=True, home=env)

    protocol_file = repo / ".snodo" / "protocol.yml"
    assert result.set_up is True
    assert result.committed is True
    assert result.left_alone == ()
    assert quality_command(protocol_file) == "pytest"
    data = yaml.safe_load(protocol_file.read_text(encoding="utf-8"))
    assert data["metadata"]["template_name"] == "solo"
    assert validate_protocol(protocol_file) == []
    assert run_git(repo, "status", "--porcelain").stdout == ""

    validated = subprocess.run(
        [sys.executable, "-m", "snodo", "protocol", "validate", str(protocol_file)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert validated.returncode == 0, validated.stdout + validated.stderr
    assert "valid" in validated.stdout


def test_own_project_can_change_test_command(env, tmp_path):
    configure_identity()
    repo = make_repo(tmp_path / "changed-command", files={"pyproject.toml": "[project]\nname='x'\n"})
    changed = "python -m unittest discover -s tests"

    choice = choose_own_project(repo, home=env)
    assert describe_house_rules(choice).test_command == "pytest"
    assert describe_house_rules(choice, test_command=changed).test_command == changed

    result = set_up_house_rules(choice, trusted=True, test_command=changed, home=env)

    protocol_file = repo / ".snodo" / "protocol.yml"
    assert result.set_up is True
    assert result.rules.test_command == changed
    assert quality_command(protocol_file) == changed
    assert validate_protocol(protocol_file) == []
    assert run_git(repo, "status", "--porcelain").stdout == ""


def test_without_yes_nothing_is_written(env, tmp_path):
    configure_identity()
    repo = make_repo(tmp_path / "no-consent", files={"pyproject.toml": "[project]\nname='x'\n"})
    choice = choose_own_project(repo, home=env)
    head_before = run_git(repo, "rev-parse", "HEAD").stdout

    result = set_up_house_rules(choice, home=env)

    assert result.set_up is False
    assert result.kept_existing is False
    assert result.trusted is False
    assert result.written_files == ()
    assert result.committed is False
    assert result.commit is None
    assert "Nothing was written" in result.sentence
    assert not (repo / ".snodo").exists()
    assert run_git(repo, "rev-parse", "HEAD").stdout == head_before
    assert run_git(repo, "status", "--porcelain").stdout == ""


def test_existing_protocol_is_kept(env, tmp_path):
    configure_identity()
    existing_text = "protocol_id: mine\nname: Mine\n"
    repo = make_repo(
        tmp_path / "has-protocol",
        files={".snodo/protocol.yml": existing_text},
    )
    choice = choose_own_project(repo, home=env)
    head_before = run_git(repo, "rev-parse", "HEAD").stdout

    result = set_up_house_rules(choice, trusted=True, home=env)

    protocol_file = repo / ".snodo" / "protocol.yml"
    assert result.set_up is False
    assert result.kept_existing is True
    assert result.committed is False
    assert result.commit is None
    assert result.written_files == ()
    assert "kept" in result.sentence
    assert protocol_file.read_text(encoding="utf-8") == existing_text
    assert run_git(repo, "rev-parse", "HEAD").stdout == head_before
    assert run_git(repo, "status", "--porcelain").stdout == ""


def test_uncommitted_person_file_stays_uncommitted_and_is_named(env, tmp_path):
    configure_identity()
    repo = make_repo(tmp_path / "has-changes", files={"pyproject.toml": "[project]\nname='x'\n"})
    (repo / "notes.txt").write_text("my notes\n", encoding="utf-8")
    (repo / "README.md").write_text("# Changed by person\n", encoding="utf-8")
    choice = choose_own_project(repo, home=env)

    result = set_up_house_rules(choice, trusted=True, home=env)

    assert result.set_up is True
    assert result.committed is True
    assert "notes.txt" in result.left_alone
    assert "README.md" in result.left_alone
    assert ".snodo/protocol.yml" not in result.left_alone
    assert (repo / "notes.txt").read_text(encoding="utf-8") == "my notes\n"
    assert (repo / "README.md").read_text(encoding="utf-8") == "# Changed by person\n"
    assert run_git(repo, "ls-files", "--error-unmatch", "notes.txt", check=False).returncode != 0
    assert run_git(repo, "ls-files", "--error-unmatch", ".snodo/protocol.yml").returncode == 0
    latest_files = set(
        run_git(repo, "show", "--pretty=format:", "--name-only", "HEAD").stdout.splitlines()
    )
    assert latest_files == {".snodo/protocol.yml"}


def test_running_folder_never_changes(env, tmp_path, monkeypatch):
    configure_identity()
    working = tmp_path / "somewhere-else"
    working.mkdir()
    repo = make_repo(tmp_path / "own-folder", files={"pyproject.toml": "[project]\nname='x'\n"})
    monkeypatch.chdir(working)

    choice = choose_own_project(repo, home=env)
    assert Path.cwd() == working
    describe_house_rules(choice)
    assert Path.cwd() == working
    set_up_house_rules(choice, trusted=False, home=env)
    assert Path.cwd() == working
    set_up_house_rules(choice, trusted=True, home=env)
    assert Path.cwd() == working


def test_describe_without_a_detected_test_command(env, tmp_path):
    configure_identity()
    repo = make_repo(tmp_path / "plain")
    choice = choose_own_project(repo, home=env)

    rules = describe_house_rules(choice)

    assert rules.test_command is None
    assert rules.test_command_editable is True
    assert rules.before_code
    assert rules.after_code


def _clone_snapshot(path):
    return {
        str(item.relative_to(path)): item.read_bytes()
        for item in path.rglob("*")
        if item.is_file() and ".git" not in item.parts
    }


def _house_rules_step(steps):
    return next(item for item in steps if item.id == "house_rules")


def test_clone_can_answer_the_trust_question_once(env, tmp_path):
    configure_identity()
    source = make_repo(
        tmp_path / "source",
        files={".snodo/protocol.yml": "protocol_id: solo\nname: Solo\n"},
    )
    clone = tmp_path / "clone"
    run_git(tmp_path, "clone", str(source), str(clone))
    choice = choose_own_project(clone, home=env)
    protocol_file = clone / ".snodo" / "protocol.yml"
    protocol_text = protocol_file.read_text(encoding="utf-8")

    before = _house_rules_step(get_steps())
    assert before.done is False
    assert any(
        "own house rules" in sentence and "trust question" in sentence
        for sentence in before.missing
    )
    assert before.commands == ("snodo start",)

    declined = set_up_house_rules(choice, trusted=False, home=env)
    assert declined.kept_existing is True
    assert declined.written_files == ()
    assert "remembered" in declined.sentence.lower()
    memory = load_start(env)
    assert memory.trusted_project is None
    assert memory.trusted_fingerprint is None
    assert _house_rules_step(get_steps()).done is False

    snapshot = _clone_snapshot(clone)
    head_before = run_git(clone, "rev-parse", "HEAD").stdout

    accepted = set_up_house_rules(choice, trusted=True, home=env)

    assert accepted.set_up is False
    assert accepted.kept_existing is True
    assert accepted.committed is False
    assert accepted.commit is None
    assert accepted.written_files == ()
    assert "kept" in accepted.sentence
    assert _clone_snapshot(clone) == snapshot
    assert run_git(clone, "status", "--porcelain").stdout == ""
    assert run_git(clone, "rev-parse", "HEAD").stdout == head_before
    memory = load_start(env)
    assert memory.trusted_project == str(clone.resolve())
    assert memory.trusted_fingerprint == hashlib.sha256(
        protocol_text.encode("utf-8")
    ).hexdigest()
    assert protocol_text not in (env / "start.json").read_text(encoding="utf-8")
    after = _house_rules_step(get_steps())
    assert after.done is True
    assert after.fact == str(protocol_file)

    protocol_file.write_text(protocol_text + "# changed later\n", encoding="utf-8")
    changed = _house_rules_step(get_steps())
    assert changed.done is False
    assert any(
        "own house rules" in sentence and "trust question" in sentence
        for sentence in changed.missing
    )
    assert changed.commands == ("snodo start",)

    accepted_again = set_up_house_rules(choice, trusted=True, home=env)
    assert accepted_again.kept_existing is True
    assert _house_rules_step(get_steps()).done is True


def test_clone_no_answer_clears_a_plain_no(env, tmp_path):
    configure_identity()
    source = make_repo(
        tmp_path / "source-no",
        files={".snodo/protocol.yml": "protocol_id: solo\n"},
    )
    clone = tmp_path / "clone-no"
    run_git(tmp_path, "clone", str(source), str(clone))
    choice = choose_own_project(clone, home=env)

    accepted = set_up_house_rules(choice, trusted=True, home=env)
    assert accepted.kept_existing is True
    assert _house_rules_step(get_steps()).done is True
    head_before = run_git(clone, "rev-parse", "HEAD").stdout

    declined = set_up_house_rules(choice, trusted=False, home=env)

    assert "remembered" in declined.sentence.lower()
    memory = load_start(env)
    assert memory.trusted_project is None
    assert memory.trusted_fingerprint is None
    assert _house_rules_step(get_steps()).done is False
    assert run_git(clone, "rev-parse", "HEAD").stdout == head_before
    assert run_git(clone, "status", "--porcelain").stdout == ""


def test_gitignore_with_person_changes_is_left_alone(env, tmp_path):
    configure_identity()
    repo = make_repo(
        tmp_path / "dirty-gitignore",
        files={
            ".gitignore": "*.log\n",
            "pyproject.toml": "[project]\nname='x'\n",
        },
    )
    gitignore = repo / ".gitignore"
    gitignore.write_text("*.log\nmy-notes.txt\n", encoding="utf-8")
    head_before = run_git(repo, "rev-parse", "HEAD").stdout.strip()
    choice = choose_own_project(repo, home=env)

    result = set_up_house_rules(choice, trusted=True, home=env)

    assert result.set_up is True
    assert ".gitignore" in result.left_alone
    assert ".gitignore" not in result.written_files
    assert "my-notes.txt" in gitignore.read_text(encoding="utf-8")
    assert "my-notes.txt" not in run_git(repo, "show", "HEAD:.gitignore").stdout
    changed = set(
        run_git(repo, "diff", "--name-only", head_before, "HEAD").stdout.splitlines()
    )
    assert changed == {".snodo/protocol.yml"}
    latest_files = set(
        run_git(repo, "show", "--pretty=format:", "--name-only", "HEAD").stdout.splitlines()
    )
    assert latest_files == {".snodo/protocol.yml"}
    assert run_git(repo, "status", "--porcelain", "--", ".gitignore").stdout.strip()
