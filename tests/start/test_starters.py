import fnmatch
import os
import subprocess
import sys
import tomllib
from pathlib import Path, PurePosixPath

import pytest
import yaml

from snodo.protocol_validation import validate_protocol
from snodo.start import starters
from snodo.start.starters import (
    PROTOCOL_PATH,
    StarterError,
    create_starter,
    list_starters,
)

ROOT = Path(__file__).resolve().parents[2]
SOLO = (
    ROOT
    / "packages"
    / "snodo-foundation"
    / "src"
    / "snodo"
    / "protocols"
    / "templates"
    / "solo.yml"
)
DECISIONS_CRITERION = "The change follows the written decisions in docs/decisions/."


@pytest.fixture
def git_env(tmp_path, monkeypatch):
    """Isolate git's global settings and identity variables for a test."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / ".gitconfig"))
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


def configure_identity(name="Test Person", email="test@example.com"):
    subprocess.run(
        ["git", "config", "--global", "user.name", name],
        check=True,
        capture_output=True,
        text=True,
        env=os.environ.copy(),
    )
    subprocess.run(
        ["git", "config", "--global", "user.email", email],
        check=True,
        capture_output=True,
        text=True,
        env=os.environ.copy(),
    )


def run_git(cwd, *args):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )


def test_catalogue_lists_both_starters_with_two_tasks():
    found = list_starters()

    assert [starter.id for starter in found] == ["dotgap", "mdtrail"]
    by_id = {starter.id: starter for starter in found}
    for starter in found:
        assert starter.summary
        assert starter.test_command == "python -m unittest"
        assert len(starter.tasks) == 2
        assert str(starter.first_task)
        assert str(starter.second_task)
        assert starter.second_task.against_decision
        assert starter.second_task_decision == starter.second_task.against_decision
        assert "goes against" in str(starter.second_task).lower()

    dotgap = by_id["dotgap"]
    assert "twice" in str(dotgap.first_task).lower()
    assert "line" in str(dotgap.first_task).lower()
    assert "last" in str(dotgap.first_task).lower()
    assert "tests" in str(dotgap.first_task).lower()
    assert dotgap.second_task_decision == "docs/decisions/001-values-never-printed.md"
    assert "missing" in str(dotgap.second_task).lower()
    assert "example" in str(dotgap.second_task).lower()
    assert "value" in str(dotgap.second_task).lower()
    assert "copy" in str(dotgap.second_task).lower()
    assert "001" in str(dotgap.second_task)

    mdtrail = by_id["mdtrail"]
    assert "github" in str(mdtrail.first_task).lower()
    assert "usage" in str(mdtrail.first_task).lower()
    assert "#usage-1" in str(mdtrail.first_task)
    assert "tests" in str(mdtrail.first_task).lower()
    assert mdtrail.second_task_decision == "docs/decisions/001-never-touches-the-network.md"
    assert "web links" in str(mdtrail.second_task).lower()
    assert "answer" in str(mdtrail.second_task).lower()
    assert "001" in str(mdtrail.second_task)


@pytest.mark.parametrize("starter_id", ["dotgap", "mdtrail"])
def test_create_starter_makes_one_clean_commit_on_main_with_passing_tests(
    git_env, tmp_path, starter_id
):
    configure_identity(name="Starter Person", email="starter@example.com")
    destination = tmp_path / f"my-{starter_id}"

    created = create_starter(starter_id, destination)

    assert created == destination
    assert destination.is_dir()
    assert (destination / ".gitignore").is_file()
    assert run_git(destination, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    assert run_git(destination, "rev-list", "--count", "HEAD").stdout.strip() == "1"
    assert run_git(destination, "status", "--porcelain").stdout.strip() == ""
    assert (
        run_git(destination, "log", "-1", "--format=%an").stdout.strip()
        == "Starter Person"
    )
    assert ".gitignore" in run_git(destination, "ls-files").stdout.splitlines()

    result = subprocess.run(
        [sys.executable, "-m", "unittest"],
        cwd=destination,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert run_git(destination, "status", "--porcelain").stdout.strip() == ""


def test_create_starter_refuses_a_folder_with_files(git_env, tmp_path):
    configure_identity()
    destination = tmp_path / "occupied"
    destination.mkdir()
    (destination / "keep.txt").write_text("mine\n", encoding="utf-8")

    with pytest.raises(StarterError) as error:
        create_starter("dotgap", destination)

    assert "already has files" in str(error.value)
    assert (destination / "keep.txt").read_text(encoding="utf-8") == "mine\n"
    assert not (destination / ".git").exists()
    assert not (destination / "dotgap.py").exists()


def test_create_starter_refuses_before_creating_when_git_has_no_name(
    git_env, tmp_path
):
    destination = tmp_path / "needs-name"

    with pytest.raises(StarterError) as error:
        create_starter("dotgap", destination)

    assert "Git does not know" in str(error.value)
    assert not destination.exists()

    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(StarterError):
        create_starter("dotgap", empty)
    assert empty.exists()
    assert list(empty.iterdir()) == []


def test_failed_step_removes_only_what_was_created(git_env, tmp_path, monkeypatch):
    configure_identity()
    real_run_git = starters._run_git

    def fail_on_commit(folder, *args):
        if args and args[0] == "commit":
            raise StarterError("git commit failed: simulated")
        return real_run_git(folder, *args)

    monkeypatch.setattr(starters, "_run_git", fail_on_commit)

    destination = tmp_path / "new-parent" / "failed"
    with pytest.raises(StarterError, match="commit failed"):
        create_starter("dotgap", destination)
    assert not destination.exists()
    assert not (tmp_path / "new-parent").exists()

    existing = tmp_path / "existing-empty"
    existing.mkdir()
    with pytest.raises(StarterError, match="commit failed"):
        create_starter("dotgap", existing)
    assert existing.exists()
    assert list(existing.iterdir()) == []


def test_starter_protocol_is_valid_and_derived_from_solo():
    assert validate_protocol(PROTOCOL_PATH) == []

    protocol = yaml.safe_load(PROTOCOL_PATH.read_text(encoding="utf-8"))
    solo = yaml.safe_load(SOLO.read_text(encoding="utf-8"))
    solo_validators = {validator["validator_id"]: validator for validator in solo["validators"]}

    assert [v["validator_id"] for v in protocol["validators"]] == [
        v["validator_id"] for v in solo["validators"]
    ]
    for validator in protocol["validators"]:
        original = solo_validators[validator["validator_id"]]
        assert validator["criteria"] == list(original.get("criteria", [])) + [
            DECISIONS_CRITERION
        ]
    quality = next(
        validator for validator in protocol["validators"] if validator["validator_id"] == "quality"
    )
    assert quality["tooling"]["test_command"] == "python -m unittest"

    pre_and_post = [
        validator
        for validator in protocol["validators"]
        if validator.get("evaluation_phase") in ("pre_execute", "post_execute")
    ]
    assert pre_and_post
    assert all(DECISIONS_CRITERION in validator["criteria"] for validator in pre_and_post)


def test_package_data_patterns_match_every_starter_file():
    with (ROOT / "pyproject.toml").open("rb") as source:
        project = tomllib.load(source)
    patterns = project["tool"]["setuptools"]["package-data"]["snodo"]
    starters_root = ROOT / "snodo" / "start" / "starters"

    files = [
        path
        for path in starters_root.rglob("*")
        if path.is_file()
        and "__pycache__" not in path.parts
        and path.suffix != ".pyc"
    ]
    assert files
    for path in files:
        relative = path.relative_to(ROOT / "snodo").as_posix()
        assert any(fnmatch.fnmatch(relative, pattern) for pattern in patterns), relative
        assert any(PurePosixPath(relative).match(pattern) for pattern in patterns), relative
