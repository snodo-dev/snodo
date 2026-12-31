"""Routing tests for the Makefile's local gate fallback.

The gate targets choose between the remote host over ssh and
``scripts/gate_remote.sh`` in this checkout. These tests pin that choice using
``make -n`` only: no gate runs, and the only ``ssh`` anywhere on PATH is a stub
that is never executed. A change that sends a container back to ssh fails here.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MAKE = shutil.which("make")

pytestmark = pytest.mark.skipif(MAKE is None, reason="make is not available")

_TOOLS = (
    "awk",
    "cat",
    "cut",
    "env",
    "getconf",
    "git",
    "head",
    "nproc",
    "sed",
    "sysctl",
    "tr",
    "uname",
)


def _make_bin(tmp_path: Path, *, with_ssh: bool) -> Path:
    """A PATH holding the tools make needs, with or without a stub ssh."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for tool in _TOOLS:
        found = shutil.which(tool)
        if found and not (bin_dir / tool).exists():
            (bin_dir / tool).symlink_to(found)
    if with_ssh:
        stub = bin_dir / "ssh"
        stub.write_text("#!/bin/sh\nexit 97\n", encoding="utf-8")
        stub.chmod(0o755)
    return bin_dir


def _home(tmp_path: Path, ssh_config: str | None = None) -> Path:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    if ssh_config is not None:
        ssh_dir = home / ".ssh"
        ssh_dir.mkdir(exist_ok=True)
        (ssh_dir / "config").write_text(ssh_config, encoding="utf-8")
    return home


GPU2_CONFIG = (
    "Host GPU2\n"
    "  HostName gate.example.invalid\n"
    "  User gateuser\n"
)

OTHER_HOST_CONFIG = (
    "Host other-gate\n"
    "  HostName other.example.invalid\n"
    "  User otheruser\n"
)


def _run_make(
    home: Path, bin_dir: Path, *args: str, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess:
    env = {
        "HOME": str(home),
        "PATH": str(bin_dir),
        "LANG": "C",
        "LC_ALL": "C",
    }
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [MAKE, "-n", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def _assert_local_recipe(proc: subprocess.CompletedProcess, target: str) -> str:
    assert proc.returncode == 0, proc.stderr
    output = proc.stdout
    assert not re.search(r"(?m)^\s*(?:@)?(?:\S*/)?ssh(?:\s|$)", output), (
        f"the local {target} recipe must not call ssh:\n{output}"
    )
    target_pattern = re.compile(
        rf"bash scripts/gate_remote\.sh {re.escape(target)}(?:\s|$)"
    )
    matching = [
        line for line in output.splitlines() if target_pattern.search(line)
    ]
    assert len(matching) == 1, (
        f"expected one local recipe line running {target}, got:\n{output}"
    )
    line = matching[0]
    for variable in ("GATE_HOME=", "GATE_ROOT=", "GATE_JOBS=", "CHANGELOG_BASE="):
        assert variable in line, (
            f"local {target} recipe must pass {variable} to gate_remote.sh:\n{line}"
        )
    return output


def _assert_remote_recipe(proc: subprocess.CompletedProcess, target: str) -> str:
    assert proc.returncode == 0, proc.stderr
    output = proc.stdout
    assert re.search(
        rf"(?m)^\s*ssh\s+.*bash scripts/gate_remote\.sh {re.escape(target)}\b",
        output,
    ), f"expected the remote ssh recipe for {target}, got:\n{output}"
    return output


def test_home_without_ssh_config_uses_local_gate(tmp_path: Path):
    home = _home(tmp_path)
    bin_dir = _make_bin(tmp_path, with_ssh=True)

    proc = _run_make(home, bin_dir, "gate-task")

    output = _assert_local_recipe(proc, "gate-task")
    assert "scripts/gate_remote.sh gate-task" in output


def test_gpu2_in_ssh_config_uses_remote_gate(tmp_path: Path):
    home = _home(tmp_path, GPU2_CONFIG)
    bin_dir = _make_bin(tmp_path, with_ssh=True)

    proc = _run_make(home, bin_dir, "gate-task")

    _assert_remote_recipe(proc, "gate-task")


def test_other_hosts_in_ssh_config_stay_local(tmp_path: Path):
    home = _home(tmp_path, OTHER_HOST_CONFIG)
    bin_dir = _make_bin(tmp_path, with_ssh=True)

    proc = _run_make(home, bin_dir, "gate-task")

    _assert_local_recipe(proc, "gate-task")


def test_gpu2_config_without_ssh_on_path_stays_local(tmp_path: Path):
    home = _home(tmp_path, GPU2_CONFIG)
    bin_dir = _make_bin(tmp_path, with_ssh=False)

    proc = _run_make(home, bin_dir, "gate-task")

    _assert_local_recipe(proc, "gate-task")


def test_gate_mode_local_forces_local_even_with_gpu2(tmp_path: Path):
    home = _home(tmp_path, GPU2_CONFIG)
    bin_dir = _make_bin(tmp_path, with_ssh=True)

    proc = _run_make(home, bin_dir, "GATE_MODE=local", "gate-task")

    output = _assert_local_recipe(proc, "gate-task")
    assert "GATE_MODE=local" in output


def test_gate_mode_remote_forces_remote_without_gpu2(tmp_path: Path):
    home = _home(tmp_path, OTHER_HOST_CONFIG)
    bin_dir = _make_bin(tmp_path, with_ssh=True)

    proc = _run_make(home, bin_dir, "GATE_MODE=remote", "gate-task")

    _assert_remote_recipe(proc, "gate-task")


def test_gate_mode_rejects_unknown_value(tmp_path: Path):
    home = _home(tmp_path, GPU2_CONFIG)
    bin_dir = _make_bin(tmp_path, with_ssh=True)

    proc = _run_make(home, bin_dir, "GATE_MODE=bogus", "gate-task")

    assert proc.returncode != 0
    assert "GATE_MODE" in proc.stdout + proc.stderr


@pytest.mark.parametrize("target", ["gate", "gate-ci", "gate-task"])
def test_each_local_target_names_itself_and_never_pushes(tmp_path: Path, target: str):
    home = _home(tmp_path, OTHER_HOST_CONFIG)
    bin_dir = _make_bin(tmp_path, with_ssh=True)

    proc = _run_make(home, bin_dir, target)

    output = _assert_local_recipe(proc, target)
    assert "git push" not in output
    for other in {"gate", "gate-ci", "gate-task"} - {target}:
        assert f"bash scripts/gate_remote.sh {other}\n" not in output


# --- gate-task compares against the local base branch, not the remote ---------
# These run `make -n` inside a temporary git repository so the Makefile's base
# calculation is exercised against real history: an unpushed change on the base
# branch must not be in the comparison unless the ticket itself touches it.


def _git(repo: Path, *args: str) -> str:
    env = os.environ.copy()
    for key in (
        "GIT_DIR",
        "GIT_WORK_TREE",
        "SNODO_BASE_BRANCH",
        "SNODO_PLAN_INTEGRATION_BRANCH",
    ):
        env.pop(key, None)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    return subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def _write_commit(repo: Path, files: dict[str, str], message: str) -> str:
    for relative, content in files.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", message)
    return _git(repo, "rev-parse", "HEAD")


def _init_repo(tmp_path: Path) -> tuple[Path, Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(repo, "config", "user.email", "gate@example.invalid")
    _git(repo, "config", "user.name", "Gate Test")
    _git(repo, "config", "commit.gpgsign", "false")
    first = _write_commit(
        repo,
        {
            "pyproject.toml": 'version = "0.0.0"\n',
            ".snodo/protocol.yml": "a: 1\n",
            "src/snodo/widget.py": "def widget():\n    return 1\n",
            "tests/test_widget.py": (
                "from snodo.widget import widget\n\n"
                "def test_widget():\n    assert widget() == 1\n"
            ),
        },
        "initial",
    )
    _git(repo, "update-ref", "refs/remotes/origin/main", first)
    return repo, home, first


def _repo_make(
    repo: Path,
    home: Path,
    target: str,
    *,
    extra_env: dict[str, str] | None = None,
    extra_args: tuple[str, ...] = (),
) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    for key in (
        "GATE_BASE",
        "GATE_TASK_BASE",
        "SNODO_BASE_BRANCH",
        "SNODO_PLAN_INTEGRATION_BRANCH",
        "GATE_HOME",
        "GATE_ROOT",
        "GATE_JOBS",
        "GATE_SLOTS",
        "GATE_MODE",
    ):
        env.pop(key, None)
    env["HOME"] = str(home)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [MAKE, "-n", "-f", str(ROOT / "Makefile"), *extra_args, "GATE_MODE=local", target],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )


def _recipe_line(proc: subprocess.CompletedProcess, target: str) -> str:
    assert proc.returncode == 0, proc.stderr
    pattern = re.compile(rf"bash scripts/gate_remote\.sh {re.escape(target)}(?:\s|$|')")
    lines = [line for line in proc.stdout.splitlines() if pattern.search(line)]
    assert len(lines) == 1, f"expected one {target} recipe line, got:\n{proc.stdout}"
    return lines[0]


def _base_value(line: str, name: str) -> str:
    match = re.search(
        rf"(?:^|\s){re.escape(name)}=(?:'([^']*)'|\"([^\"]*)\"|([^\s]+))", line
    )
    assert match, f"{name} missing from recipe line: {line}"
    return next(group for group in match.groups() if group is not None)


def _select(repo: Path, base: str) -> list[str]:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "select_affected_tests.py"), "--base", base],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.splitlines()


def test_gate_task_ignores_unpushed_base_branch_protocol_change(tmp_path: Path):
    repo, home, remote_main = _init_repo(tmp_path)
    base_branch = _write_commit(
        repo, {".snodo/protocol.yml": "a: 2\n"}, "unpushed base change"
    )
    _git(repo, "checkout", "-qb", "feature")
    _write_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "feature change"
    )

    line = _recipe_line(_repo_make(repo, home, "gate-task"), "gate-task")
    assert _base_value(line, "CHANGELOG_BASE") == remote_main
    assert _base_value(line, "GATE_TASK_BASE") == base_branch
    assert _select(repo, base_branch) == ["tests/test_widget.py"]


def test_gate_task_branch_changing_protocol_itself_runs_the_whole_suite(tmp_path: Path):
    repo, home, remote_main = _init_repo(tmp_path)
    base_branch = _write_commit(
        repo, {".snodo/protocol.yml": "a: 2\n"}, "unpushed base change"
    )
    _git(repo, "checkout", "-qb", "feature")
    _write_commit(repo, {".snodo/protocol.yml": "a: 3\n"}, "ticket protocol change")

    line = _recipe_line(_repo_make(repo, home, "gate-task"), "gate-task")
    assert _base_value(line, "CHANGELOG_BASE") == remote_main
    task_base = _base_value(line, "GATE_TASK_BASE")
    assert task_base == base_branch
    assert _select(repo, task_base) == ["tests/"]


def test_gate_task_on_base_branch_keeps_todays_comparison(tmp_path: Path):
    repo, home, remote_main = _init_repo(tmp_path)
    _write_commit(repo, {".snodo/protocol.yml": "a: 2\n"}, "unpushed base change")

    line = _recipe_line(_repo_make(repo, home, "gate-task"), "gate-task")
    assert _base_value(line, "CHANGELOG_BASE") == remote_main
    assert _base_value(line, "GATE_TASK_BASE") == remote_main
    assert _select(repo, remote_main) == ["tests/"]


def test_gate_task_without_local_base_branch_keeps_todays_comparison(tmp_path: Path):
    repo, home, remote_main = _init_repo(tmp_path)
    _git(repo, "checkout", "-qb", "feature")
    _write_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "feature change"
    )
    _git(repo, "branch", "-D", "main")

    line = _recipe_line(_repo_make(repo, home, "gate-task"), "gate-task")
    assert _base_value(line, "CHANGELOG_BASE") == remote_main
    assert _base_value(line, "GATE_TASK_BASE") == remote_main


def test_gate_task_honors_snodo_base_branch(tmp_path: Path):
    repo, home, remote_main = _init_repo(tmp_path)
    _git(repo, "checkout", "-qb", "release")
    release_base = _write_commit(
        repo, {".snodo/protocol.yml": "a: 2\n"}, "release protocol change"
    )
    _git(repo, "checkout", "-qb", "feature")
    _write_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "feature change"
    )

    default_line = _recipe_line(_repo_make(repo, home, "gate-task"), "gate-task")
    assert _base_value(default_line, "GATE_TASK_BASE") == remote_main

    release_line = _recipe_line(
        _repo_make(repo, home, "gate-task", extra_env={"SNODO_BASE_BRANCH": "release"}),
        "gate-task",
    )
    assert _base_value(release_line, "CHANGELOG_BASE") == remote_main
    assert _base_value(release_line, "GATE_TASK_BASE") == release_base
    assert _select(repo, release_base) == ["tests/test_widget.py"]


def test_gate_task_base_branch_shell_characters_are_not_executed(tmp_path: Path):
    repo, home, remote_main = _init_repo(tmp_path)
    _git(repo, "checkout", "-qb", "feature")
    _write_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "feature change"
    )
    marker = tmp_path / "executed"
    hostile = f"main'; touch {marker}; echo '"

    line = _recipe_line(
        _repo_make(repo, home, "gate-task", extra_env={"SNODO_BASE_BRANCH": hostile}),
        "gate-task",
    )
    assert not marker.exists(), "SNODO_BASE_BRANCH was executed as a shell command"
    assert _base_value(line, "CHANGELOG_BASE") == remote_main
    assert _base_value(line, "GATE_TASK_BASE") == remote_main


def test_gate_task_base_can_be_overridden_on_the_command_line(tmp_path: Path):
    repo, home, remote_main = _init_repo(tmp_path)
    _write_commit(repo, {".snodo/protocol.yml": "a: 2\n"}, "unpushed base change")

    line = _recipe_line(
        _repo_make(repo, home, "gate-task", extra_args=("GATE_TASK_BASE=chosen",)),
        "gate-task",
    )
    assert _base_value(line, "CHANGELOG_BASE") == remote_main
    assert _base_value(line, "GATE_TASK_BASE") == "chosen"


def _plan_ticket_repo(tmp_path: Path) -> tuple[Path, Path, str, str]:
    repo, home, remote_main = _init_repo(tmp_path)
    _git(repo, "checkout", "-qb", "plan/demo/integration")
    plan_base = _write_commit(
        repo, {".snodo/protocol.yml": "a: 2\n"}, "plan protocol change"
    )
    _git(repo, "checkout", "-qb", "ticket")
    _write_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "ticket change"
    )
    return repo, home, remote_main, plan_base


def test_gate_task_compares_ticket_with_plan_branch(tmp_path: Path):
    repo, home, remote_main, plan_base = _plan_ticket_repo(tmp_path)

    line = _recipe_line(
        _repo_make(
            repo,
            home,
            "gate-task",
            extra_env={"SNODO_PLAN_INTEGRATION_BRANCH": "plan/demo/integration"},
        ),
        "gate-task",
    )
    assert _base_value(line, "CHANGELOG_BASE") == remote_main
    assert _base_value(line, "GATE_TASK_BASE") == plan_base
    assert _select(repo, plan_base) == ["tests/test_widget.py"]
    assert _select(repo, remote_main) == ["tests/"]


def test_gate_task_after_plan_branch_merged_into_ticket_again(tmp_path: Path):
    repo, home, remote_main, _ = _plan_ticket_repo(tmp_path)
    _git(repo, "checkout", "-q", "plan/demo/integration")
    merged_plan = _write_commit(
        repo, {".snodo/protocol.yml": "a: 3\n"}, "later plan change"
    )
    _git(repo, "checkout", "-q", "ticket")
    _git(repo, "merge", "--no-ff", "-m", "merge plan", "plan/demo/integration")

    line = _recipe_line(
        _repo_make(
            repo,
            home,
            "gate-task",
            extra_env={"SNODO_PLAN_INTEGRATION_BRANCH": "plan/demo/integration"},
        ),
        "gate-task",
    )
    assert _base_value(line, "CHANGELOG_BASE") == remote_main
    assert _base_value(line, "GATE_TASK_BASE") == merged_plan
    assert _select(repo, merged_plan) == ["tests/test_widget.py"]


def test_gate_task_on_plan_branch_compares_with_base_branch(tmp_path: Path):
    repo, home, remote_main = _init_repo(tmp_path)
    base_branch = _write_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "base change"
    )
    _git(repo, "checkout", "-qb", "plan/demo/integration")
    _write_commit(repo, {".snodo/protocol.yml": "a: 2\n"}, "plan protocol change")

    line = _recipe_line(
        _repo_make(
            repo,
            home,
            "gate-task",
            extra_env={"SNODO_PLAN_INTEGRATION_BRANCH": "plan/demo/integration"},
        ),
        "gate-task",
    )
    assert _base_value(line, "CHANGELOG_BASE") == remote_main
    assert _base_value(line, "GATE_TASK_BASE") == base_branch
    assert _select(repo, base_branch) == ["tests/"]


def test_gate_task_missing_plan_branch_keeps_todays_comparison(tmp_path: Path):
    repo, home, remote_main = _init_repo(tmp_path)
    base_branch = _write_commit(
        repo, {".snodo/protocol.yml": "a: 2\n"}, "unpushed base change"
    )
    _git(repo, "checkout", "-qb", "feature")
    _write_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "feature change"
    )

    line = _recipe_line(
        _repo_make(
            repo,
            home,
            "gate-task",
            extra_env={"SNODO_PLAN_INTEGRATION_BRANCH": "plan/missing/integration"},
        ),
        "gate-task",
    )
    assert _base_value(line, "CHANGELOG_BASE") == remote_main
    assert _base_value(line, "GATE_TASK_BASE") == base_branch
    assert _select(repo, base_branch) == ["tests/test_widget.py"]


def test_gate_task_plan_branch_shell_characters_are_not_executed(tmp_path: Path):
    repo, home, remote_main = _init_repo(tmp_path)
    _git(repo, "checkout", "-qb", "feature")
    _write_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "feature change"
    )
    marker = tmp_path / "executed"
    hostile = f"main'; touch {marker}; echo '"

    line = _recipe_line(
        _repo_make(
            repo,
            home,
            "gate-task",
            extra_env={"SNODO_PLAN_INTEGRATION_BRANCH": hostile},
        ),
        "gate-task",
    )
    assert not marker.exists(), "SNODO_PLAN_INTEGRATION_BRANCH was executed"
    assert _base_value(line, "CHANGELOG_BASE") == remote_main
    assert _base_value(line, "GATE_TASK_BASE") == remote_main


def test_changelog_base_is_unchanged_in_all_three_local_gates(tmp_path: Path):
    repo, home, remote_main = _init_repo(tmp_path)
    _write_commit(repo, {".snodo/protocol.yml": "a: 2\n"}, "unpushed base change")
    _git(repo, "checkout", "-qb", "feature")
    _write_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "feature change"
    )

    for target in ("gate", "gate-ci", "gate-task"):
        line = _recipe_line(_repo_make(repo, home, target), target)
        assert _base_value(line, "CHANGELOG_BASE") == remote_main
