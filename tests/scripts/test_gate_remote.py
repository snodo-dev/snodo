"""The remote gate's process lifetime (Fixes #304).

A gate runs over a terminal so a hangup reaches the remote process group, and
``scripts/gate_remote.sh`` is what catches that hangup and tears the group down
— pytest and every worker with it. These tests exercise that file and the remote (ssh)
Makefile wiring around it, not the gate host, and hold the two promises the fix
makes:

* a normal gate's exit status and output are unchanged; and
* an interrupted gate leaves none of its process tree running.

The tests here pin the remote (ssh) path. Choosing between the remote and local
paths, and the local recipes, are covered by the local-fallback tests in
``tests/scripts/test_gate_local_fallback.py``.

A canary proves the lifetime test can fail: a supervisor with no trap, hung up
the same way, leaves the descendant it spawned behind. The fast cases run a
probe rather than the suite, so each costs a process and a signal; one case
runs a real ``pytest -n`` to prove the tree pytest actually builds goes down.
"""

from __future__ import annotations

import itertools
import os
import pty
import re
import select
import signal
import shutil
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATE_REMOTE = ROOT / "scripts" / "gate_remote.sh"
MAKEFILE = ROOT / "Makefile"

_counter = itertools.count()


def _unique_sleep() -> str:
    """A sleep duration no other process on the machine shares.

    The probe's child is found by its duration alone, so a collision with some
    unrelated sleep would make the survivor count a lie in either direction.
    """
    return str(6_000_000 + os.getpid() % 100_000 + next(_counter) * 7)


def _bash(script: str, *, session: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["bash", "-c", script],
        capture_output=True,
        text=True,
        start_new_session=session,
    )


def _pids_matching(pattern: str) -> set[int]:
    """PIDs whose full command line matches *pattern* (a regex for pgrep -f)."""
    out = subprocess.run(
        ["pgrep", "-f", pattern], capture_output=True, text=True
    ).stdout
    return {int(pid) for pid in out.split()}


def _wait_until_gone(pattern: str, timeout: float = 10.0) -> set[int]:
    """Wait for every match to exit; return whatever is still alive after."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        survivors = _pids_matching(pattern)
        if not survivors:
            return survivors
        time.sleep(0.1)
    return _pids_matching(pattern)


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _supervise_command(command: list[str], slot_root: Path) -> str:
    """A bash program that sources the real wrapper and supervises *command*."""
    argv = " ".join(f'"{part}"' for part in command)
    return (
        f'source "{GATE_REMOTE}"\n'
        f'export GATE_ROOT="{slot_root}" GATE_SLOTS=2\n'
        f"gate_supervise {argv}\n"
    )


def _start(program: str) -> subprocess.Popen:
    return subprocess.Popen(
        ["bash", "-c", program],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )


def _run_on_raw_pty(program: str, tmp_path: Path) -> bytes:
    """Run *program* with its stdin/stdout/stderr on a raw-mode pty.

    ``ssh -tt`` does not hand the remote command a cooked terminal: it copies
    the operator's raw termios onto the pty, which clears ``opost``. Running the
    probe this way reproduces exactly that, so a wrapper that leaves
    post-processing off emits bare LFs.
    """
    master, slave = pty.openpty()
    attrs = termios.tcgetattr(slave)
    attrs[1] &= ~termios.OPOST
    termios.tcsetattr(slave, termios.TCSANOW, attrs)
    env = dict(os.environ, GATE_ROOT=str(tmp_path), GATE_SLOTS="2")
    proc = subprocess.Popen(
        ["bash", "-c", program],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=env,
        start_new_session=True,
    )
    os.close(slave)
    output = b""
    try:
        while True:
            ready, _, _ = select.select([master], [], [], 5.0)
            if not ready:
                if proc.poll() is not None:
                    break
                continue
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            output += chunk
    finally:
        _kill_group(proc.pid)
        proc.wait(timeout=5)
        os.close(master)
    return output


def _await_child(pattern: str, proc: subprocess.Popen, timeout: float = 10.0) -> None:
    """Wait until the probe's child exists, or fail with the wrapper's output."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _pids_matching(pattern):
            return
        if proc.poll() is not None:
            _, err = proc.communicate(timeout=5)
            pytest.fail(f"gate_supervise exited before the probe ran: {err!r}")
        time.sleep(0.1)
    pytest.fail("the probe's child never started")


@pytest.fixture
def probe(tmp_path: Path):
    """A gate-like command: a leader that spawns a child, then loops.

    The child is the point. A wrapper that only kills its immediate command
    leaves the child running — exactly the orphaned worker the ticket is about
    — so the assertion looks for the child, not the leader.
    """
    sleep_arg = _unique_sleep()
    script = tmp_path / "probe.sh"
    script.write_text(
        "#!/usr/bin/env bash\n"
        "echo PROBE_START\n"
        f"sleep {sleep_arg} &\n"
        "wait\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    yield script, sleep_arg
    subprocess.run(["pkill", "-9", "-f", f"sleep {sleep_arg}"], capture_output=True)


# --- the normal gate is untouched -------------------------------------------


@pytest.mark.parametrize("status", [0, 7])
def test_gate_supervise_carries_the_exit_status(tmp_path: Path, status: int):
    """A failing check still fails the gate; pipefail keeps `cat` from masking it."""
    proc = _bash(
        f'source "{GATE_REMOTE}"\n'
        f'export GATE_ROOT="{tmp_path}" GATE_SLOTS=2\n'
        f'gate_supervise bash -c "exit {status}"'
    )
    assert proc.returncode == status, (
        f"gate_supervise turned exit {status} into {proc.returncode}; "
        "a failed check would report success"
    )


def test_gate_supervise_leaves_output_byte_for_byte_unchanged(tmp_path: Path):
    """The pty must not colour or re-terminate the checks' output.

    The same bytes piped through the wrapper and written straight to a pipe
    must match: if the terminal leaked through, the output would grow CRs and
    colour escapes and a clean gate would print something new.
    """
    program = r"printf 'first\nsecond\n'; printf 'err\n' 1>&2"
    plain = _bash(program)
    supervised = _bash(
        f'source "{GATE_REMOTE}"\n'
        f'export GATE_ROOT="{tmp_path}" GATE_SLOTS=2\n'
        f"gate_supervise {program}"
    )
    assert supervised.returncode == plain.returncode
    assert supervised.stdout == plain.stdout, (
        "the wrapper changed the gate's stdout; a clean gate must print what "
        "it always did"
    )


def test_gate_output_lines_begin_at_column_zero_on_a_raw_pty(tmp_path: Path):
    """A gate's output must land in rows, not march off as a staircase.

    ``ssh -tt`` copies the operator's raw termios onto the remote pty, clearing
    ``opost``. With ``opost`` off, ``onlcr`` does nothing and a bare LF moves
    down a row without returning to column zero, so every line starts where the
    last one ended. The wrapper must turn output post-processing back on: each
    line below has to be followed by CR before LF.
    """
    program = r"printf 'one\ntwo\nthree\n'"
    output = _run_on_raw_pty(
        f'source "{GATE_REMOTE}"\n'
        f'export GATE_ROOT="{tmp_path}" GATE_SLOTS=2\n'
        f"gate_supervise {program}",
        tmp_path,
    )
    assert output.endswith(b"one\r\ntwo\r\nthree\r\n"), (
        "a gate's output staircased on a raw terminal: each line must return "
        f"to column zero before the next (got {output!r})"
    )


def test_column_zero_setting_is_not_silently_swallowed():
    """The setting the output's readability depends on must not be hidden.

    The staircase fix was a no-op behind ``2>/dev/null || true``: a failure
    there left every line starting where the last one ended, and nothing said
    so. If the call is still made, it must not swallow its own failure.
    """
    text = GATE_REMOTE.read_text(encoding="utf-8")
    assert "stty opost onlcr" in text, (
        "the wrapper must turn output post-processing back on; onlcr alone is "
        "inert while opost is off, which is the state ssh -tt leaves the pty in"
    )
    for line in text.splitlines():
        if "stty" in line and "opost" in line:
            assert "2>/dev/null" not in line, (
                "the setting the output depends on must not discard its error"
            )
            assert "|| true" not in line, (
                "the setting the output depends on must not swallow its failure"
            )


# --- the interrupted gate leaves nothing behind -----------------------------


@pytest.mark.parametrize("sig", [signal.SIGHUP, signal.SIGINT, signal.SIGTERM])
def test_interrupted_gate_leaves_no_descendant(probe, tmp_path: Path, sig: int):
    """A hangup — or an interrupt, or a kill — takes the whole group down.

    The signal goes to the supervising shell the way a pty hangup reaches it:
    the shell is a session leader, and its trap forwards the signal to the
    process group (the gate *and* the child it spawned).
    """
    probe_script, sleep_arg = probe
    proc = _start(_supervise_command(["bash", str(probe_script)], tmp_path))
    try:
        _await_child(f"sleep {sleep_arg}", proc)
        os.kill(proc.pid, sig)
        survivors = _wait_until_gone(f"sleep {sleep_arg}")
        assert not survivors, (
            f"SIG{sig.name} left the gate's child running ({sorted(survivors)}); "
            "a remote command that outlives its client is the fault"
        )
    finally:
        _kill_group(proc.pid)
        proc.wait(timeout=5)


def test_interrupted_xdist_run_leaves_no_pytest_or_worker(probe, tmp_path: Path):
    """The tree a real pytest -n builds is the tree that must die (Fixes #304).

    The probe here is the same pytest the gate runs, scoped to one generated
    test that spawns a uniquely named child and then sleeps. Interrupting the
    supervised run must leave neither the child nor a pytest process for this
    run behind — the controller and its xdist workers are what saturated the
    host when an interrupted gate orphaned them.
    """
    _, sleep_arg = probe
    run_dir = tmp_path / "xdist-run"
    run_dir.mkdir()
    (run_dir / "test_slow_probe.py").write_text(
        "import subprocess, time\n"
        "\n"
        "def test_slow_probe():\n"
        f"    subprocess.Popen(['sleep', '{sleep_arg}'])\n"
        "    time.sleep(120)\n",
        encoding="utf-8",
    )
    marker = re.escape(str(run_dir))
    proc = _start(
        _supervise_command(
            [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "no:cacheprovider",
                "-n",
                "2",
                "-q",
                str(run_dir),
            ],
            tmp_path,
        )
    )
    try:
        _await_child(f"sleep {sleep_arg}", proc, timeout=30.0)
        os.kill(proc.pid, signal.SIGTERM)
        assert not _wait_until_gone(f"sleep {sleep_arg}"), (
            "an interrupted xdist run left a test's child running"
        )
        assert not _wait_until_gone(marker), (
            "an interrupted xdist run left a pytest process for this run running"
        )
    finally:
        _kill_group(proc.pid)
        subprocess.run(["pkill", "-9", "-f", f"sleep {sleep_arg}"], capture_output=True)
        subprocess.run(["pkill", "-9", "-f", marker], capture_output=True)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def test_canary_a_supervisor_with_no_trap_leaks_the_descendant(probe, tmp_path: Path):
    """Canary (#58): prove the lifetime test can tell the fix from the fault.

    The same probe, hung up the same way, under a supervisor with the trap
    removed, must leave its child behind. If this ever stops failing, the test
    above has stopped testing anything.
    """
    probe_script, sleep_arg = probe
    naive = (
        f'"{probe_script}" &\n'
        "gate_pid=$!\n"
        'wait "$gate_pid"\n'
    )
    proc = _start(naive)
    try:
        _await_child(f"sleep {sleep_arg}", proc)
        os.kill(proc.pid, signal.SIGHUP)
        proc.wait(timeout=5)
        time.sleep(0.5)
        survivors = _pids_matching(f"sleep {sleep_arg}")
        assert survivors, (
            "a supervisor with no trap was expected to orphan the probe's "
            "child; the lifetime test would no longer be able to fail"
        )
    finally:
        _kill_group(proc.pid)
        subprocess.run(["pkill", "-9", "-f", f"sleep {sleep_arg}"], capture_output=True)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


def test_a_detached_child_is_reaped_too(tmp_path: Path):
    """A child in its own session is still the gate's child.

    ``snodo.jobs.runner.spawn_background`` starts jobs with
    ``start_new_session=True``, so their process group is not the gate's and a
    plain group signal walks past them. The reaper walks the descendant tree,
    which is what reaches a child that called setsid.
    """
    sleep_arg = _unique_sleep()
    script = tmp_path / "detached_probe.sh"
    script.write_text(
        "#!/usr/bin/env bash\n"
        "echo PROBE_START\n"
        "python3 -c \"import subprocess,time; "
        f"subprocess.Popen(['sleep','{sleep_arg}'], start_new_session=True); "
        "time.sleep(12345)\"\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    proc = _start(_supervise_command(["bash", str(script)], tmp_path))
    try:
        _await_child(f"sleep {sleep_arg}", proc)
        os.kill(proc.pid, signal.SIGTERM)
        survivors = _wait_until_gone(f"sleep {sleep_arg}")
        assert not survivors, (
            "a detached child survived the hangup; a gate whose jobs daemonise "
            f"would still leak after an interrupt ({sorted(survivors)})"
        )
    finally:
        _kill_group(proc.pid)
        subprocess.run(["pkill", "-9", "-f", f"sleep {sleep_arg}"], capture_output=True)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


# --- the Makefile asks for the mechanism the wrapper relies on --------------
# These assertions pin the remote (ssh) recipes. Whether a gate takes the remote
# path or the local fallback is decided by the routing tests in
# tests/scripts/test_gate_local_fallback.py, not here.


def test_gate_targets_run_the_wrapper_over_a_terminal():
    """The hangup only reaches the gate if `ssh` allocates the terminal.

    This covers the remote (ssh) path; choosing between remote and local is
    covered by the local-fallback tests. ``-tt`` is the mechanism: without it a
    killed `make` or a dropped link leaves the remote group with no controlling
    terminal to hang up. The wrapper is what holds the trap, and GATE_SLOTS is
    the bound. Losing any of the three silently restores the fault this fixes.
    """
    text = MAKEFILE.read_text(encoding="utf-8")
    assert "GATE_SSH   = ssh -q -tt $(GATE_HOST)" in text, (
        "the gate must run over a terminal; without -tt a hangup never reaches "
        "the remote process group"
    )
    assert "bash scripts/gate_remote.sh gate'" in text
    assert "bash scripts/gate_remote.sh gate-ci'" in text
    assert "bash scripts/gate_remote.sh gate-task'" in text
    assert "GATE_SLOTS ?= 2" in text, (
        "concurrent gates must be bounded so a burst cannot saturate the host"
    )
    assert "GATE_JOBS" in text


def test_gate_pytest_invocation_has_a_per_test_timeout():
    """A hung gate test must fail before the outer 600-second budget."""
    text = GATE_REMOTE.read_text(encoding="utf-8")
    gate_case = text.split("    gate)", 1)[1].split("    gate-ci)", 1)[0]
    assert "--timeout=60" in gate_case
    assert "--timeout-method=signal" in gate_case


def test_gate_narrates_phases_separately_from_suite_output(tmp_path: Path):
    text = GATE_REMOTE.read_text(encoding="utf-8")
    assert "waiting for a slot" in text and "still waiting for a slot" in text
    assert "timed out waiting for a slot" in text
    assert "syncing dependencies" in text and "starting test suite" in text
    # Phase messages use the preserved stderr descriptor, not the gate's
    # stdout stream, which remains byte-for-byte machine-readable.
    assert "printf 'Gate: starting test suite.\\n' >&3" in text


def test_slot_wait_has_a_timeout_and_reports_elapsed_time(tmp_path: Path):
    if shutil.which("flock") is None:
        pytest.skip("flock is not installed")
    slot_dir = tmp_path / ".gate-slots"
    slot_dir.mkdir()
    # Hold both slots in another process so the supervisor must time out.
    lock = subprocess.Popen(
        ["bash", "-c", f'exec 8>"{slot_dir}/slot0"; flock -n 8; sleep 20'],
        start_new_session=True,
    )
    lock2 = subprocess.Popen(
        ["bash", "-c", f'exec 8>"{slot_dir}/slot1"; flock -n 8; sleep 20'],
        start_new_session=True,
    )
    try:
        time.sleep(0.2)
        proc = subprocess.run(
            ["bash", "-c", f'source "{GATE_REMOTE}"; gate_supervise true'],
            env=dict(os.environ, GATE_ROOT=str(tmp_path), GATE_SLOTS="2",
                     GATE_SLOT_TIMEOUT="2", GATE_SLOT_PROGRESS_INTERVAL="1"),
            capture_output=True, text=True, timeout=8,
        )
        assert proc.returncode != 0
        assert "waiting for a slot (waited" in proc.stderr
        assert "timed out waiting for a slot" in proc.stderr
    finally:
        _kill_group(lock.pid)
        _kill_group(lock2.pid)
        lock.wait(timeout=5)
        lock2.wait(timeout=5)


@pytest.mark.parametrize(
    ("selection", "expected_pytest", "expected_notice"),
    [
        ("tests/scripts/test_gate_remote.py\ntests/test_hello.py", "tests/scripts/test_gate_remote.py tests/test_hello.py", "tests/scripts/test_gate_remote.py tests/test_hello.py"),
        ("tests/", "tests/", "tests/"),
        ("", None, "no tests"),
    ],
)
def test_gate_task_selector_outcomes(tmp_path: Path, selection: str, expected_pytest: str | None, expected_notice: str):
    """Task gate selects tests locally and keeps the rest of the gate runnable."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls"
    log.touch()
    uv = bin_dir / "uv"
    uv.write_text(
        '#!/usr/bin/env bash\n'
        'if [[ "$*" == *"scripts/select_affected_tests.py"* ]]; then\n'
        '  printf "%s\\n" "$SELECTION" | sed "/^$/d"\n'
        '  exit "${SELECTOR_STATUS:-0}"\n'
        'fi\n'
        'printf "%s\\n" "$*" >> "$CALL_LOG"\n',
        encoding="utf-8",
    )
    uv.chmod(0o755)
    proc = subprocess.run(
        ["bash", "-c", f'exec 3>&2; source "{GATE_REMOTE}"; gate_run gate-task'],
        cwd=ROOT,
        env=dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", CALL_LOG=str(log),
                 SELECTION=selection, CHANGELOG_BASE="base", GATE_JOBS="2"),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    pytest_calls = [call for call in calls if "pytest" in call]
    if expected_pytest is None:
        assert not pytest_calls
    else:
        assert expected_pytest in pytest_calls[0]
    assert expected_notice in proc.stderr
    assert "does not decide" in proc.stderr
    assert all(check in "\n".join(calls) for check in ("ruff", "lint-imports", "enforce_file_length"))


@pytest.mark.parametrize(
    ("pytest_status", "pytest_output", "expected_status", "expected_notice"),
    [
        (5, "4 e2e tests were deselected by the default marker filter\nno tests ran in 1.2s", 0,
         "the e2e set is not covered by this gate"),
        (1, "1 failed, 2 passed", 1, None),
    ],
)
def test_gate_task_handles_only_e2e_deselection(tmp_path: Path, pytest_status: int,
                                                 pytest_output: str, expected_status: int,
                                                 expected_notice: str | None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls"
    log.touch()
    uv = bin_dir / "uv"
    uv.write_text(
        '#!/usr/bin/env bash\n'
        'if [[ "$*" == *"scripts/select_affected_tests.py"* ]]; then echo tests/e2e/test_queue_run.py; exit 0; fi\n'
        'printf "%s\\n" "$*" >> "$CALL_LOG"\n'
        'if [[ "$*" == *"pytest"* ]]; then printf "%s\\n" "$PYTEST_OUTPUT"; exit "$PYTEST_STATUS"; fi\n',
        encoding="utf-8",
    )
    uv.chmod(0o755)
    proc = subprocess.run(
        ["bash", "-c", f'exec 3>&2; source "{GATE_REMOTE}"; gate_run gate-task'], cwd=ROOT,
        env=dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", CALL_LOG=str(log),
                 CHANGELOG_BASE="base", GATE_JOBS="2", PYTEST_STATUS=str(pytest_status),
                 PYTEST_OUTPUT=pytest_output), capture_output=True, text=True,
    )
    assert proc.returncode == expected_status
    if expected_notice:
        assert expected_notice in proc.stderr
        assert "ruff" in log.read_text(encoding="utf-8")
    else:
        assert "ruff" not in log.read_text(encoding="utf-8")


def test_gate_task_selector_failure_fails_before_checks(tmp_path: Path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls"
    log.touch()
    uv = bin_dir / "uv"
    uv.write_text(
        '#!/usr/bin/env bash\n'
        'if [[ "$*" == *"scripts/select_affected_tests.py"* ]]; then exit 9; fi\n'
        'printf "%s\\n" "$*" >> "$CALL_LOG"\n', encoding="utf-8"
    )
    uv.chmod(0o755)
    proc = subprocess.run(
        ["bash", "-c", f'exec 3>&2; source "{GATE_REMOTE}"; gate_run gate-task'], cwd=ROOT,
        env=dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", CALL_LOG=str(log),
                 CHANGELOG_BASE="base", GATE_JOBS="2"), capture_output=True, text=True,
    )
    assert proc.returncode != 0
    assert "pytest" not in log.read_text(encoding="utf-8")


def test_gate_task_is_wired_through_makefile():
    text = MAKEFILE.read_text(encoding="utf-8")
    assert "gate-task: gate-init _gate-push" in text
    assert "bash scripts/gate_remote.sh gate-task'" in text


# --- gate-task compares against the local base branch, not the remote ---------
# The remote recipe is still evaluated in the temporary git repository that
# computes the base; `make -n` shows the value ssh would carry to the gate host.


def _repo_git(repo: Path, *args: str) -> str:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "SNODO_BASE_BRANCH"):
        env.pop(key, None)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    return subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


def _repo_commit(repo: Path, files: dict[str, str], message: str) -> str:
    for relative, content in files.items():
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _repo_git(repo, "add", "-A")
    _repo_git(repo, "commit", "-qm", message)
    return _repo_git(repo, "rev-parse", "HEAD")


def _init_gate_repo(tmp_path: Path) -> tuple[Path, Path, str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    _repo_git(repo, "init", "-q")
    _repo_git(repo, "symbolic-ref", "HEAD", "refs/heads/main")
    _repo_git(repo, "config", "user.email", "gate@example.invalid")
    _repo_git(repo, "config", "user.name", "Gate Test")
    _repo_git(repo, "config", "commit.gpgsign", "false")
    first = _repo_commit(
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
    _repo_git(repo, "update-ref", "refs/remotes/origin/main", first)
    return repo, home, first


def _remote_repo_make(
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
        [
            shutil.which("make") or "make",
            "-n",
            "-f",
            str(MAKEFILE),
            *extra_args,
            "GATE_MODE=remote",
            target,
        ],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
    )


def _remote_recipe_line(proc: subprocess.CompletedProcess, target: str) -> str:
    assert proc.returncode == 0, proc.stderr
    pattern = re.compile(rf"bash scripts/gate_remote\.sh {re.escape(target)}(?:\s|$|')")
    lines = [line for line in proc.stdout.splitlines() if pattern.search(line)]
    assert len(lines) == 1, f"expected one {target} recipe line, got:\n{proc.stdout}"
    return lines[0]


def _remote_base_value(line: str, name: str) -> str:
    match = re.search(
        rf"(?:^|\s){re.escape(name)}=(?:'([^']*)'|\"([^\"]*)\"|([^\s]+))", line
    )
    assert match, f"{name} missing from recipe line: {line}"
    return next(group for group in match.groups() if group is not None)


def _repo_select(repo: Path, base: str) -> list[str]:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "select_affected_tests.py"), "--base", base],
        cwd=repo,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.splitlines()


def test_remote_gate_task_ignores_unpushed_base_branch_protocol_change(tmp_path: Path):
    repo, home, remote_main = _init_gate_repo(tmp_path)
    base_branch = _repo_commit(
        repo, {".snodo/protocol.yml": "a: 2\n"}, "unpushed base change"
    )
    _repo_git(repo, "checkout", "-qb", "feature")
    _repo_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "feature change"
    )

    line = _remote_recipe_line(_remote_repo_make(repo, home, "gate-task"), "gate-task")
    assert _remote_base_value(line, "CHANGELOG_BASE") == remote_main
    assert _remote_base_value(line, "GATE_TASK_BASE") == base_branch
    assert _repo_select(repo, base_branch) == ["tests/test_widget.py"]


def test_remote_gate_task_branch_changing_protocol_itself_runs_whole_suite(tmp_path: Path):
    repo, home, remote_main = _init_gate_repo(tmp_path)
    base_branch = _repo_commit(
        repo, {".snodo/protocol.yml": "a: 2\n"}, "unpushed base change"
    )
    _repo_git(repo, "checkout", "-qb", "feature")
    _repo_commit(repo, {".snodo/protocol.yml": "a: 3\n"}, "ticket protocol change")

    line = _remote_recipe_line(_remote_repo_make(repo, home, "gate-task"), "gate-task")
    assert _remote_base_value(line, "CHANGELOG_BASE") == remote_main
    task_base = _remote_base_value(line, "GATE_TASK_BASE")
    assert task_base == base_branch
    assert _repo_select(repo, task_base) == ["tests/"]


def test_remote_gate_task_falls_back_on_base_branch_and_without_local_base(tmp_path: Path):
    repo, home, remote_main = _init_gate_repo(tmp_path)
    _repo_commit(repo, {".snodo/protocol.yml": "a: 2\n"}, "unpushed base change")
    on_main = _remote_recipe_line(
        _remote_repo_make(repo, home, "gate-task"), "gate-task"
    )
    assert _remote_base_value(on_main, "CHANGELOG_BASE") == remote_main
    assert _remote_base_value(on_main, "GATE_TASK_BASE") == remote_main

    _repo_git(repo, "checkout", "-qb", "feature", remote_main)
    _repo_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "feature change"
    )
    _repo_git(repo, "branch", "-D", "main")
    no_base = _remote_recipe_line(
        _remote_repo_make(repo, home, "gate-task"), "gate-task"
    )
    assert _remote_base_value(no_base, "CHANGELOG_BASE") == remote_main
    assert _remote_base_value(no_base, "GATE_TASK_BASE") == remote_main


def test_remote_gate_task_respects_snodo_base_branch_and_does_not_execute_it(tmp_path: Path):
    repo, home, remote_main = _init_gate_repo(tmp_path)
    _repo_git(repo, "checkout", "-qb", "release")
    release_base = _repo_commit(
        repo, {".snodo/protocol.yml": "a: 2\n"}, "release protocol change"
    )
    _repo_git(repo, "checkout", "-qb", "feature")
    _repo_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "feature change"
    )

    release_line = _remote_recipe_line(
        _remote_repo_make(
            repo, home, "gate-task", extra_env={"SNODO_BASE_BRANCH": "release"}
        ),
        "gate-task",
    )
    assert _remote_base_value(release_line, "CHANGELOG_BASE") == remote_main
    assert _remote_base_value(release_line, "GATE_TASK_BASE") == release_base
    assert _repo_select(repo, release_base) == ["tests/test_widget.py"]

    marker = tmp_path / "executed"
    hostile = f"release'; touch {marker}; echo '"
    _remote_recipe_line(
        _remote_repo_make(
            repo, home, "gate-task", extra_env={"SNODO_BASE_BRANCH": hostile}
        ),
        "gate-task",
    )
    assert not marker.exists(), "SNODO_BASE_BRANCH was executed as a shell command"


def test_remote_changelog_base_is_unchanged_in_all_three_gates(tmp_path: Path):
    repo, home, remote_main = _init_gate_repo(tmp_path)
    _repo_commit(repo, {".snodo/protocol.yml": "a: 2\n"}, "unpushed base change")
    _repo_git(repo, "checkout", "-qb", "feature")
    _repo_commit(
        repo, {"src/snodo/widget.py": "def widget():\n    return 2\n"}, "feature change"
    )

    for target in ("gate", "gate-ci", "gate-task"):
        line = _remote_recipe_line(_remote_repo_make(repo, home, target), target)
        assert _remote_base_value(line, "CHANGELOG_BASE") == remote_main


def test_gate_task_passes_task_base_to_selector_and_keeps_changelog_base(tmp_path: Path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "calls"
    log.touch()
    uv = bin_dir / "uv"
    uv.write_text(
        '#!/usr/bin/env bash\n'
        'if [[ "$*" == *"scripts/select_affected_tests.py"* ]]; then\n'
        '  printf "SELECT:%s\\n" "$*" >> "$CALL_LOG"\n'
        '  echo tests/test_hello.py\n'
        '  exit 0\n'
        'fi\n'
        'if [[ "$*" == *"pytest"* ]]; then\n'
        '  printf "PYTEST:%s\\n" "$*" >> "$CALL_LOG"\n'
        '  exit 0\n'
        'fi\n'
        'printf "%s|%s|%s\\n" "$*" "${CHANGELOG_BASE:-}" "${GATE_TASK_BASE:-}" >> "$CALL_LOG"\n',
        encoding="utf-8",
    )
    uv.chmod(0o755)
    proc = subprocess.run(
        ["bash", "-c", f'exec 3>&2; source "{GATE_REMOTE}"; gate_run gate-task'],
        cwd=ROOT,
        env=dict(
            os.environ,
            PATH=f"{bin_dir}:{os.environ['PATH']}",
            CALL_LOG=str(log),
            CHANGELOG_BASE="changelog-base",
            GATE_TASK_BASE="task-base",
            GATE_JOBS="2",
        ),
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert any(
        call.startswith("SELECT:run python scripts/select_affected_tests.py --base task-base")
        for call in calls
    ), calls
    assert any(
        call.startswith("run python scripts/enforce_changelog.py --mode gate|changelog-base|")
        for call in calls
    ), calls


# --- old gate copies are cleaned up -----------------------------------------
# Each worktree leaves a full checkout and .venv under GATE_ROOT; a gate marks
# its own copy in .git and reaps marked siblings that are no longer in use.

_GATE_MARK = Path(".git") / "gate-last-used"
_GIB_KIB = 1024 * 1024


def _gate_copy(root: Path, name: str, age: int | None = None) -> Path:
    folder = root / name
    (folder / ".git").mkdir(parents=True, exist_ok=True)
    if age is not None:
        (folder / _GATE_MARK).write_text(
            str(int(time.time()) - age), encoding="utf-8"
        )
    return folder


def _clean(root: Path, own: Path, *, extra_env: dict[str, str] | None = None):
    env = dict(os.environ, GATE_ROOT=str(root))
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["bash", "-c", f'exec 3>&2; source "{GATE_REMOTE}"; gate_clean_copies'],
        cwd=own,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )


def _fake_df(bin_dir: Path, free_kib: int) -> None:
    df = bin_dir / "df"
    df.write_text(
        "#!/usr/bin/env bash\n"
        "printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\\n'\n"
        f"printf 'fake 100 0 {free_kib} 0%% /fake\\n'\n",
        encoding="utf-8",
    )
    df.chmod(0o755)


def test_clean_copies_removes_old_marked_and_keeps_the_rest(tmp_path: Path):
    root = tmp_path / "gates"
    root.mkdir()
    old = _gate_copy(root, "old", 25 * 3600)
    young = _gate_copy(root, "young", 3600)
    unmarked = _gate_copy(root, "unmarked")
    hidden = _gate_copy(root, ".hidden", 25 * 3600)
    outside = tmp_path / "outside"
    (outside / ".git").mkdir(parents=True)
    (outside / _GATE_MARK).write_text(str(int(time.time()) - 25 * 3600))
    link = root / "link"
    link.symlink_to(outside, target_is_directory=True)
    own = _gate_copy(root, "own", 25 * 3600)

    progress = tmp_path / "progress"
    env = dict(os.environ, GATE_ROOT=str(root))
    proc = subprocess.run(
        [
            "bash",
            "-c",
            f'exec 3>"{progress}"; source "{GATE_REMOTE}"; gate_clean_copies',
        ],
        cwd=own,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert proc.returncode == 0, proc.stderr
    assert not old.exists(), "a marked copy older than 24 hours must be removed"
    assert young.exists(), "a marked copy younger than 2 hours is in use"
    assert unmarked.exists(), "a folder without the mark must stay"
    assert hidden.exists(), "a hidden folder must stay"
    assert link.is_symlink() and outside.exists(), "a symbolic link must stay"
    assert own.exists(), "the run's own copy must stay"
    assert int((own / _GATE_MARK).read_text().strip()) >= int(time.time()) - 60
    line = progress.read_text(encoding="utf-8")
    assert line.count("\n") == 1, line
    assert "removed 1 old gate folders" in line and "free" in line


def test_clean_copies_low_space_removes_oldest_until_two_hour_boundary(
    tmp_path: Path,
):
    root = tmp_path / "gates"
    root.mkdir()
    g5 = _gate_copy(root, "g5", 5 * 3600)
    g4 = _gate_copy(root, "g4", 4 * 3600)
    g3 = _gate_copy(root, "g3", 3 * 3600)
    g1 = _gate_copy(root, "g1", 3600)
    own = _gate_copy(root, "own")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _fake_df(bin_dir, 1000)
    rm_log = tmp_path / "rm.log"
    rm = bin_dir / "rm"
    rm.write_text(
        "#!/usr/bin/env bash\n"
        'printf "%s\\n" "$*" >> "$RM_LOG"\n'
        'exec /bin/rm "$@"\n',
        encoding="utf-8",
    )
    rm.chmod(0o755)

    proc = _clean(
        root,
        own,
        extra_env={
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "RM_LOG": str(rm_log),
        },
    )

    assert proc.returncode == 0, proc.stderr
    assert not g5.exists() and not g4.exists() and not g3.exists()
    assert g1.exists(), "a copy last used 1 hour ago must stay even when space is low"
    assert own.exists()
    order = [line for line in rm_log.read_text().splitlines() if "g5" in line or "g4" in line or "g3" in line]
    assert [next(n for n in ("g5", "g4", "g3") if n in line) for line in order] == [
        "g5",
        "g4",
        "g3",
    ]
    assert "removed 3 old gate folders" in proc.stderr


def test_clean_copies_empty_gate_root_and_local_checkout_remove_nothing(
    tmp_path: Path,
):
    parent = tmp_path / "parent"
    own = _gate_copy(parent, "own")
    old = _gate_copy(parent, "old", 25 * 3600)
    proc = _clean(Path(""), own)
    assert proc.returncode == 0
    assert old.exists(), "an empty GATE_ROOT must remove nothing"

    gates = tmp_path / "gates"
    gates.mkdir()
    remote_old = _gate_copy(gates, "remote-old", 25 * 3600)
    proc = _clean(gates, own)
    assert proc.returncode == 0
    assert remote_old.exists(), "a local checkout gate must remove nothing"


def test_clean_copies_failure_does_not_fail_the_gate(tmp_path: Path):
    root = tmp_path / "gates"
    root.mkdir()
    locked = _gate_copy(root, "locked", 25 * 3600)
    removable = _gate_copy(root, "removable", 25 * 3600)
    own = _gate_copy(root, "own")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    rm = bin_dir / "rm"
    rm.write_text(
        "#!/usr/bin/env bash\n"
        'case "$*" in *locked*) exit 1 ;; esac\n'
        'exec /bin/rm "$@"\n',
        encoding="utf-8",
    )
    rm.chmod(0o755)
    env = dict(
        os.environ,
        GATE_ROOT=str(root),
        GATE_SLOTS="2",
        PATH=f"{bin_dir}:{os.environ['PATH']}",
    )
    proc = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{GATE_REMOTE}"; gate_supervise bash -c "echo GATE_RAN"',
        ],
        cwd=own,
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert proc.returncode == 0, proc.stderr
    assert "GATE_RAN" in proc.stdout
    assert locked.exists(), "a folder that cannot be removed stays"
    assert not removable.exists()
    assert "removed 1 old gate folders" in proc.stderr
