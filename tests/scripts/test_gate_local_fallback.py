"""Routing tests for the Makefile's local gate fallback.

The gate targets choose between the remote host over ssh and
``scripts/gate_remote.sh`` in this checkout. These tests pin that choice using
``make -n`` only: no gate runs, and the only ``ssh`` anywhere on PATH is a stub
that is never executed. A change that sends a container back to ssh fails here.
"""

from __future__ import annotations

import re
import shutil
import subprocess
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
