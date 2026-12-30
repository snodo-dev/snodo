"""Shared test fixtures and constants.

FILE: tests/conftest.py

TEST_SECRET: 32+ byte HMAC key to avoid JWT InsecureKeyLengthWarning
(RFC 7518 Section 3.2 recommends ≥32 bytes for SHA256).
"""

import gc
import os
import shutil
import subprocess
import tempfile
import time
import warnings
from pathlib import Path

import pytest

from snodo.paths import JOB_CONTEXT_ENV_VARS
from tests.verification_gate import build_notice

TEST_SECRET = "test-secret-key-that-is-at-least-32-bytes!!"


def _suite_repo_root() -> Path | None:
    """Return the git root of the repository the test suite runs in, or None.

    Tests must operate on isolated fixture repositories. This locates the repo
    that contains the suite so the HEAD guard can watch it.
    """
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
            check=True,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    root = out.stdout.strip()
    return Path(root) if root else None


@pytest.fixture(autouse=True)
def disable_wave_for_non_spinner_tests(monkeypatch, request):
    """Keep terminal-sensitive suite tests independent of the outer TTY."""
    if request.path.name != "test_spinner.py":
        monkeypatch.setenv("SNODO_NO_SPINNER", "1")


@pytest.fixture(autouse=True)
def normalize_browser_environment(monkeypatch):
    """Give every test the same browser surroundings regardless of the machine."""
    for name in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DISPLAY", ":0")


def _head_state(repo_root: Path) -> tuple:
    """Return (branch, commit) of *repo_root*'s HEAD."""
    branch = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo_root, capture_output=True, text=True, check=True,
    ).stdout.strip()
    commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root, capture_output=True, text=True, check=True,
    ).stdout.strip()
    return branch, commit


def _branch_set(repo_root: Path) -> set:
    """Return branch refs owned by the suite checkout, ignoring sibling work.

    Local refs are shared by linked worktrees. Snodo task/plan refs are omitted
    because concurrent jobs create and delete them routinely. Branches checked
    out in another worktree are omitted too. The suite's own branch and other
    unowned refs remain guarded, while HEAD is independently checkout-local.
    """
    out = subprocess.run(
        ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads"],
        cwd=repo_root, capture_output=True, text=True, check=True,
    ).stdout
    branches = {line for line in out.splitlines() if line}
    worktrees = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        cwd=repo_root, capture_output=True, text=True, check=True,
    ).stdout
    current_path = repo_root.resolve()
    sibling_branches: set[str] = set()
    worktree_path = None
    for line in worktrees.splitlines() + [""]:
        if line.startswith("worktree "):
            worktree_path = Path(line.removeprefix("worktree ")).resolve()
        elif line.startswith("branch refs/heads/") and worktree_path != current_path:
            sibling_branches.add(line.removeprefix("branch refs/heads/"))
        elif not line:
            worktree_path = None
    own_branch = _head_state(repo_root)[0]
    return {
        branch for branch in branches
        if branch == own_branch or (
            not branch.startswith(("task/", "plan/")) and branch not in sibling_branches
        )
    }


@pytest.fixture(scope="session", autouse=True)
def _guard_suite_repo_unchanged():
    """Fail the suite if any test mutates the repository it runs in.

    Tests must operate on isolated fixture repositories. A test that lets the
    engine's executor create a task branch in the suite's own working tree
    (e.g. by building a graph without a fixture ``project_root``) creates a
    branch and moves HEAD, silently redirecting every subsequent commit. Record
    the suite repo's HEAD and owned branch refs at session start and assert both
    are unchanged at session end. Linked worktrees share local refs, so task/plan
    namespaces and branches checked out in sibling worktrees are excluded from
    the branch snapshot; this checkout's HEAD and own/unowned refs remain guarded.

    The same invariant covers the suite repo's own ``.snodo/`` directory
    (Fixes #65): code under test is not always the project under test, and a
    cwd-relative audit log (``.snodo/audit.log``) can point here. Under
    ``-n auto`` concurrent workers then append to this file simultaneously,
    corrupt the hash chain, and break the next run. Any content written under
    the suite repo's ``.snodo/`` during the session is a test-time write
    escaping into the repository running the tests.
    """
    repo_root = _suite_repo_root()
    if repo_root is None:
        yield
        return
    before_head = _head_state(repo_root)
    before_branches = _branch_set(repo_root)
    before_snodo = _snodo_dir_state(repo_root)
    before_plans = _plans_dir_state(repo_root)
    yield
    after_head = _head_state(repo_root)
    after_branches = _branch_set(repo_root)
    after_snodo = _snodo_dir_state(repo_root)
    after_plans = _plans_dir_state(repo_root)
    assert after_head == before_head, (
        "A test mutated the repository the test suite runs in: HEAD moved from "
        f"{before_head} to {after_head}. Tests must operate on isolated fixture "
        "repositories and never create branches in or change the checkout of "
        "the suite repository."
    )
    assert after_branches == before_branches, (
        "A test created or deleted a branch in the repository the test suite "
        f"runs in: branches changed from {sorted(before_branches)} to "
        f"{sorted(after_branches)}. Tests must operate on isolated fixture "
        "repositories."
    )
    assert after_snodo == before_snodo, (
        "A test wrote under the suite repository's own .snodo/ directory: the "
        f"directory state changed from {before_snodo} to {after_snodo}. "
        "Code under test must never resolve an audit log (or any other state) "
        "relative to the repository running the tests — use an isolated "
        "fixture repository instead (Fixes #65)."
    )
    assert after_plans == before_plans, (
        "A test created, changed, or deleted a plan under the suite repository's "
        f"own .snodo/plans/: state changed from {before_plans} to {after_plans}. "
        "Plan-producing tests must use an isolated pytest temporary project. "
        "(Fixes #600)."
    )


def _snodo_dir_state(repo_root) -> dict:
    """Return a fingerprint of the suite repo's .snodo/ directory, if any.

    Maps each relative path to its size and modification time, so created,
    changed, and deleted files are detected without reading file contents.
    Absent directory -> None (no suite .snodo/ to protect).
    """
    snodo_dir = repo_root / ".snodo"
    if not snodo_dir.is_dir():
        return None
    state: dict = {}
    for p in sorted(snodo_dir.rglob("*")):
        if p.is_file():
            try:
                stat = p.stat()
                state[str(p.relative_to(snodo_dir))] = (stat.st_size, stat.st_mtime_ns)
            except OSError:
                state[str(p.relative_to(snodo_dir))] = "<unreadable>"
    return state


def _assert_suite_snodo_unchanged(
    repo_root: Path, before: dict | None, after: dict | None, nodeid: str
) -> None:
    """Attribute any suite-checkout ``.snodo/`` mutation to the test that made it."""
    before = before or {}
    after = after or {}
    changed = sorted(
        path
        for path in before.keys() | after.keys()
        if before.get(path) != after.get(path)
    )
    if changed:
        pytest.fail(
            "A test wrote under the suite repository's own .snodo/ directory: "
            f"{nodeid} changed "
            f"{', '.join(str(repo_root / '.snodo' / path) for path in changed)}. "
            "Tests must use an isolated temporary project root (Fixes #717).",
            pytrace=False,
        )


@pytest.fixture(autouse=True)
def _guard_suite_snodo_per_test(request):
    """Report suite-checkout ``.snodo/`` writes against the test that caused them."""
    repo_root = _suite_repo_root()
    if repo_root is None:
        yield
        return
    before = _snodo_dir_state(repo_root)
    yield
    after = _snodo_dir_state(repo_root)
    _assert_suite_snodo_unchanged(repo_root, before, after, request.node.nodeid)


def _plans_dir_state(repo_root: Path) -> dict | None:
    """Fingerprint the suite repository's plans, distinguishing absent from empty."""
    plans_dir = repo_root / ".snodo" / "plans"
    if not plans_dir.exists():
        return None
    state: dict = {}
    for path in sorted(plans_dir.rglob("*")):
        relative = str(path.relative_to(plans_dir))
        if path.is_dir():
            state[relative + "/"] = "directory"
        elif path.is_file():
            try:
                stat = path.stat()
                state[relative] = (stat.st_size, stat.st_mtime_ns)
            except OSError:
                state[relative] = "<unreadable>"
    return state


@pytest.fixture(scope="session", autouse=True)
def _isolate_tempdir(tmp_path_factory):
    """Redirect all temp allocation under a private per-session directory.

    On macOS ``$TMPDIR`` (``/var/folders/.../T``) is shared across every
    process and persists indefinitely. Tests that run ``init`` or resolve a
    project root via ``tempfile.mkdtemp()`` could otherwise write a ``.snodo``
    at — or walk up into — that shared root, tripping the nested-init guard
    for every other test and run on the machine. Pinning ``tempfile.tempdir``
    (and ``$TMPDIR`` for subprocesses) to an isolated session dir makes that
    impossible. Linux CI is unaffected (fresh ``/tmp`` per job).
    """
    root = str(tmp_path_factory.mktemp("snodo_session"))
    old_tempdir = tempfile.tempdir
    old_env = os.environ.get("TMPDIR")
    tempfile.tempdir = root
    os.environ["TMPDIR"] = root
    yield
    tempfile.tempdir = old_tempdir
    if old_env is None:
        os.environ.pop("TMPDIR", None)
    else:
        os.environ["TMPDIR"] = old_env


# The machine's real home, captured at conftest import — before isolate_home
# redirects $HOME. Used only by the write-tripwire below.
_MACHINE_HOME = Path.home()


def _machine_ssh_fingerprint() -> dict:
    """Fingerprint the real ``~/.ssh/NO-AGENT`` subtree by stat metadata.

    Scoped to the NO-AGENT key dir (the concrete thing a snodo test could
    write) rather than all of ~/.ssh, so an unrelated ssh-agent or
    known_hosts touch cannot make the suite flaky.  Stat only — the guard
    must not read private-key contents either.
    """
    key_dir = _MACHINE_HOME / ".ssh" / "NO-AGENT"
    if not key_dir.is_dir():
        return {}
    state: dict = {}
    for p in sorted(key_dir.rglob("*")):
        key = str(p.relative_to(key_dir))
        try:
            st = p.stat()
            state[key] = (p.is_dir(), st.st_size, round(st.st_mtime, 3))
        except OSError:
            state[key] = "unstatable"
    return state


@pytest.fixture(scope="session", autouse=True)
def isolate_home(tmp_path_factory):
    """Point $HOME (and git's global config) at a private per-session dir.

    The suite must pass on a clean checkout and must never read or write the
    real ~/.ssh or ~/.gitconfig of the machine running it. Two documented
    home-state couplings made that false:

    - RS256 signing keys: the engine's GraphBuilder refuses to build without
      ~/.ssh/NO-AGENT/snodo.pub.pem (deliberate — see signing_keys.py threat
      model). Tests previously passed only because the developer had run
      `snodo init`; `snodo init` in tests then wrote keys into the REAL home.
    - Global git config: fixtures create repos with bare `git init` and the
      tests use `main`, relying on the developer's ~/.gitconfig having
      init.defaultBranch=main and a user identity.

    Redirecting HOME at session scope (and pinning GIT_CONFIG_GLOBAL to a
    small test-owned gitconfig) removes both, and every other $HOME consumer
    — including `snodo` subprocesses in e2e tests, which inherit the env.
    A keypair is seeded into the fake home up front so graph construction is
    deterministic regardless of test order; the missing-key refusal is covered
    explicitly in tests/engine/test_missing_signing_key.py.
    """
    fake_home = tmp_path_factory.mktemp("snodo_home")
    gitconfig = fake_home / ".gitconfig"
    gitconfig.write_text(
        "[user]\n\tname = Snodo Test\n\temail = snodo-test@example.invalid\n"
        "[init]\n\tdefaultBranch = main\n"
    )
    old = {k: os.environ.get(k) for k in ("HOME", "USERPROFILE", "GIT_CONFIG_GLOBAL")}
    os.environ["HOME"] = str(fake_home)
    os.environ["USERPROFILE"] = str(fake_home)
    os.environ["GIT_CONFIG_GLOBAL"] = str(gitconfig)

    from snodo.infrastructure.signing_keys import generate_keypair

    generate_keypair()
    yield fake_home

    for key, value in old.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


@pytest.fixture(scope="session", autouse=True)
def _guard_machine_home_untouched(isolate_home):
    """Fail the session if the real ``~/.ssh/NO-AGENT`` changed while tests ran.

    isolate_home makes touching it unnecessary (HOME points at a fake home),
    so any change means some code bypassed the isolation with an absolute path
    — the exact coupling that made plan-CLI tests pass only on machines where
    someone had run `snodo init`.
    """
    before = _machine_ssh_fingerprint()
    yield
    after = _machine_ssh_fingerprint()
    assert after == before, (
        "A test created, changed, or deleted something under the real "
        f"~/.ssh/NO-AGENT of the machine running the suite "
        f"({_MACHINE_HOME / '.ssh' / 'NO-AGENT'}): it went from {before} to "
        f"{after}. Tests must operate under the isolated HOME the isolate_home "
        "fixture provides and must never read or write the machine's real "
        "signing keys."
    )


@pytest.fixture(autouse=True)
def isolate_snodo_home(monkeypatch):
    """Ensure no test reads/writes the real ~/.snodo/.

    Sets SNODO_HOME to a unique temp directory per test session
    so that resolve_home() never falls back to the real home dir.
    Also sets GIT_TERMINAL_PROMPT=0 so no test hangs on a git
    credential prompt (offline safety net), and SNODO_TOKEN_SECRET to a
    fixed shared secret so token issuance/verification is deterministic
    and the consumed-token store lives under the isolated SNODO_HOME.
    Resets the process-global audit log singleton before and after each test
    so audit events never leak across tests or touch the suite repository.
    The fixture cleans up after itself.
    """
    from snodo.infrastructure.audit import reset_global_audit_log

    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    home = tempfile.mkdtemp(prefix="snodo_test_")
    monkeypatch.setenv("SNODO_HOME", home)
    monkeypatch.setenv("SNODO_TOKEN_SECRET", TEST_SECRET)
    # The audit log is a property of the PROJECT, not the user (Fixes #111), so
    # SNODO_HOME must not redirect it. In-process tests that call get_audit_log()
    # without an explicit path would otherwise resolve to the cwd's
    # .snodo/audit.log — which, when cwd is the suite repository, is the exact
    # write-into-the-suite-repo failure #96 fixed. SNODO_AUDIT_LOG is an
    # explicit test-only override that keeps those calls off the suite repo.
    monkeypatch.setenv("SNODO_AUDIT_LOG", str(Path(home) / "audit.log"))

    reset_global_audit_log()
    yield
    reset_global_audit_log()
    shutil.rmtree(home, ignore_errors=True)


@pytest.fixture
def test_secret() -> str:
    """Return a 32+ byte secret for JWT signing in tests."""
    return TEST_SECRET


@pytest.fixture(autouse=True)
def quiesce_cloud_liveness():
    """Disarm the cloud-liveness audit listener around every test (Fixes #291).

    The listener is process-global: a test that drives ``_execute_task`` arms
    it, and a later test in the same xdist worker that happens to patch a
    sync-enabled ``ConfigManager`` and append a trigger event would otherwise
    start a real push thread. Liveness is still tested — its own module arms
    it explicitly — but no test arms it as a side effect for the next one.
    The floor timers are process-global too, so the per-session bookkeeping
    is reset here as well; a pushed-while-running session arms one, and it
    must not outlive the test that created it (Fixes #323).
    """
    from snodo.infrastructure import cloud_liveness

    cloud_liveness.uninstall()
    cloud_liveness.reset_liveness_state()
    yield
    cloud_liveness.uninstall()
    cloud_liveness.reset_liveness_state()


@pytest.fixture(autouse=True)
def quiesce_inert_settings():
    """Clear recorded inert coder-setting pairings around every test (Fixes #355)."""
    from snodo.coders.inert_settings import reset_reported_inert_settings

    reset_reported_inert_settings()
    yield
    reset_reported_inert_settings()


def pytest_configure(config: pytest.Config) -> None:
    """Validate pytest rootdir at configuration time.

    Fails loud if pytest resolves a rootdir that is not the workspace root
    (e.g., when executed from inside a package subdirectory or sub-folder).
    """
    repo_root = _suite_repo_root()
    if repo_root is None:
        return

    rootpath = getattr(config, "rootpath", None)
    resolved_root = Path(rootpath if rootpath is not None else str(config.rootdir)).resolve()
    expected_root = repo_root.resolve()
    if resolved_root != expected_root:
        raise pytest.UsageError(
            f"pytest rootdir mismatch: resolved '{resolved_root}', but workspace root is '{expected_root}'. "
            "Running pytest with a package-local or subdirectory rootdir causes silent under-collection. "
            "Run pytest from the repository root."
        )


def pytest_collection_modifyitems(session: pytest.Session, config: pytest.Config, items: list[pytest.Item]) -> None:
    """Enforce minimum collected test count when targeting the full test suite.

    Prevents silent under-collection (e.g., collecting ~450 tests instead of ~2500+).
    Only applies when running full suite paths (e.g., 'tests/' or default) without `-k` or `-m` filters.
    """
    MIN_EXPECTED_TESTS = 2000

    if config.getoption("keyword", None) or config.getoption("markexpr", None):
        return

    args = getattr(config, "args", [])
    is_full_suite = not args or all(str(arg).rstrip("/") in {"", ".", "tests"} for arg in args)

    if is_full_suite and len(items) < MIN_EXPECTED_TESTS:
        raise pytest.UsageError(
            f"Under-collection detected: collected only {len(items)} tests, but full suite expects >= {MIN_EXPECTED_TESTS}. "
            f"Rootdir: {config.rootdir}. Ensure you are targeting the full suite from the repository root."
        )


@pytest.fixture(autouse=True)
def _reset_global_mock_mode():
    """Mock mode is a process-global latch set by production code
    (engine/loop.py) and never cleared. Without this, any test that
    builds a graph with use_mock_coder=True poisons every test that
    follows it in the same process — invisible under -n auto, fatal
    under a serial run.
    """
    from snodo.coders.mock import set_mock_mode
    set_mock_mode(False)
    yield
    set_mock_mode(False)


def _live_child_processes() -> dict:
    """Return ``{pid: psutil.Process}`` for live descendants of this process.

    Zombies are excluded: a child that has already exited is not a running
    process (and CPython's :mod:`subprocess` bookkeeping reaps it on the next
    spawn), so it raises no "signal an unrelated process" risk. A live child
    is one the test started and did not end — the leak this guard exists for.

    Returns an empty map (rather than raising) if psutil is unavailable, so a
    minimal environment degrades to the thread check instead of breaking.
    """
    try:
        import psutil
    except ImportError:
        return {}
    try:
        proc = psutil.Process()
        return {
            child.pid: child
            for child in proc.children(recursive=True)
            if child.status() != psutil.STATUS_ZOMBIE
        }
    except Exception:  # noqa: BLE001 — an observer must never break the suite
        return {}


def _live_non_daemon_threads() -> dict:
    """Return ``{ident: Thread}`` for non-daemon threads other than main.

    Daemon threads are process-scoped helpers (cloud sync, SSE listeners,
    stream readers) whose lifetime the interpreter is allowed to end; a
    non-daemon thread keeps the process alive after the test returns, which is
    the leak.
    """
    import threading

    return {
        t.ident: t
        for t in threading.enumerate()
        if t is not threading.main_thread() and not t.daemon
    }


def _describe_process(proc) -> str:
    try:
        cmdline = " ".join(proc.cmdline())[:100]
        return f"pid={proc.pid} {proc.name()!r} {cmdline}"
    except Exception:  # noqa: BLE001
        return f"pid={getattr(proc, 'pid', '?')}"


#: How long a newly-seen child is given to finish exiting on its own before it
#: is called a leak. A background job wrapper writes its terminal state and
#: then exits; a waiter can observe the state a few milliseconds before the
#: process is gone. The drain keeps that ordinary hand-off from reading as a
#: leak while still catching a child that is genuinely still running.
_LEAK_DRAIN_SECONDS = 2.0


@pytest.fixture(autouse=True)
def _guard_no_leaked_work(request):
    """Fail a test that leaves a live child process or non-daemon thread.

    The leak that motivated this (Fixes #258): GitPython's default object DB
    lazily starts a persistent ``git cat-file --batch-check`` child, and ends
    it only from ``Repo.__del__`` during a later cyclic-GC pass. A test that
    opened a repo without closing it could therefore have the child terminated
    — ``Popen.terminate()`` is ``os.kill(pid, SIGTERM)`` — *after its own test
    had returned*, while another test's process-wide ``patch("os.kill")`` was
    active. The extra recorded signal looked like a flaky assertion; it was
    really a test signalling a process it never created.

    A test may not leave work running: whatever it starts must be given a
    defined end before it returns. This is a no-dependency autouse fixture, so
    it is set up before the test's own fixtures and torn down after they have
    released what they held; the live process/thread set at that point is the
    baseline plus only genuine leaks.

    Leaked children are terminated and reaped so one leak cannot poison later
    tests; the failure is reported against the test that introduced it.
    """
    before_children = set(_live_child_processes())
    before_threads = set(_live_non_daemon_threads())
    yield

    leaked_children = {
        pid: proc
        for pid, proc in _live_child_processes().items()
        if pid not in before_children
    }
    if leaked_children:
        # A Repo the test no longer holds ends its git children when it is
        # collected. Do that here, inside the test that opened it, so the
        # result does not depend on when the next collection happens to run.
        gc.collect()
        # Give an already-exiting child a bounded moment to finish; only one
        # still alive after the drain is a leak.
        deadline = time.monotonic() + _LEAK_DRAIN_SECONDS
        while time.monotonic() < deadline:
            time.sleep(0.05)
            leaked_children = {
                pid: proc
                for pid, proc in _live_child_processes().items()
                if pid not in before_children
            }
            if not leaked_children:
                break

    leaked_threads = {
        ident: t
        for ident, t in _live_non_daemon_threads().items()
        if ident not in before_threads
    }
    if not leaked_children and not leaked_threads:
        return

    details = []
    if leaked_children:
        details.append(
            "live child process(es): " + "; ".join(
                _describe_process(p) for p in leaked_children.values()
            )
        )
        for proc in leaked_children.values():
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001 — best-effort cleanup
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
    if leaked_threads:
        details.append(
            "non-daemon thread(s): " + ", ".join(
                f"{t.name} (ident={ident})" for ident, t in leaked_threads.items()
            )
        )

    pytest.fail(
        f"TEST LEAKED running work into later tests in {request.node.nodeid}: "
        + "; ".join(details)
        + ". End whatever the test started before it returns — close git repos "
        "through snodo.tools.git.open_repo (which spawns no persistent child), "
        "join or daemonise threads, and kill+reap subprocesses (Fixes #258).",
        pytrace=False,
    )


def _get_system_tmp_roots() -> set[Path]:
    roots = {
        Path("/tmp").resolve(),
        Path("/var/tmp").resolve(),
        Path("/private/tmp").resolve(),
        Path("/private/var/tmp").resolve(),
    }
    tmpdir_env = os.environ.get("TMPDIR")
    if tmpdir_env:
        try:
            roots.add(Path(tmpdir_env).resolve())
        except Exception:
            pass
    try:
        roots.add(Path(tempfile.gettempdir()).resolve())
    except Exception:
        pass
    for p in list(roots):
        p_str = str(p).replace("\\", "/")
        if p.name == "T" and ("var/folders" in p_str or "private/var/folders" in p_str):
            roots.add(p)
    return roots


def pytest_sessionstart(session):
    # A test runner launched by a Snodo job inherits the dispatcher's project
    # context. Clear it before collection or tests can resolve the real project
    # and dispatch nested jobs against it.
    for key in JOB_CONTEXT_ENV_VARS:
        os.environ.pop(key, None)
    _E2E_DESELECTED[0] = 0
    _WORKER_E2E_DESELECTED[0] = 0
    for root in _get_system_tmp_roots():
        target = root / ".snodo"
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        elif target.is_file():
            target.unlink(missing_ok=True)


@pytest.fixture(autouse=True)
def _guard_no_temp_snodo_leak(request):
    old_snodo_env = {
        k: os.environ[k]
        for k in ["SNODO_PROJECT_ROOT", "SNODO_JOB_ID", "SNODO_WORKTREE_PATH", "SNODO_HOME"]
        if k in os.environ
    }
    yield
    for k in ["SNODO_PROJECT_ROOT", "SNODO_JOB_ID", "SNODO_WORKTREE_PATH", "SNODO_HOME"]:
        if k in old_snodo_env:
            os.environ[k] = old_snodo_env[k]
        else:
            os.environ.pop(k, None)
    for root in _get_system_tmp_roots():
        target = root / ".snodo"
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            pytest.fail(f"TEST LEAKED .snodo TO {root}: {request.node.nodeid}", pytrace=False)


@pytest.fixture(autouse=True)
def _guard_no_env_leak(request):
    """Fail a test that mutates os.environ without undoing it.

    ``provider_env`` and friends write to ``os.environ`` directly rather than
    through ``monkeypatch``, so nothing restores them and the change survives
    into every later test in the same process — a third instance of today's
    global-state leaks (repo mutation, stray ``.snodo``, and now env vars). The
    env vars simply were not covered by the existing guards.

    This mirrors them. It is a no-dependency autouse fixture, so pytest sets it
    up before the ``monkeypatch``-backed isolation fixtures and tears it down
    after they have undone their own ``setenv``/``delenv`` changes. The
    environment at teardown is therefore the baseline plus only what no fixture
    cleaned up — i.e. genuine leaks. Those are reverted (so one leak cannot
    poison the rest of the run) and reported against the offending test.

    A handful of names are exempt: pytest's own per-phase bookkeeping, and
    process-wide defaults that third-party libraries set lazily on first import
    (tiktoken's ``TIKTOKEN_CACHE_DIR``). These are left set rather than
    scrubbed, so they become part of the ambient baseline and are not flagged on
    later tests — unlike a per-test leak, which is reverted and fails.
    """
    baseline = dict(os.environ)
    yield
    exempt = {"PYTEST_CURRENT_TEST", "TIKTOKEN_CACHE_DIR"}
    added = sorted(set(os.environ) - set(baseline) - exempt)
    removed = sorted(set(baseline) - set(os.environ) - exempt)
    changed = sorted(
        k for k in (set(os.environ) & set(baseline)) - exempt if os.environ[k] != baseline[k]
    )
    if added or removed or changed:
        # Revert only the leaked keys, so exempt/ambient vars are untouched.
        for key in added:
            os.environ.pop(key, None)
        for key in removed:
            os.environ[key] = baseline[key]
        for key in changed:
            os.environ[key] = baseline[key]
        pytest.fail(
            "TEST LEAKED environment variables: mutated os.environ without "
            f"undoing it — added={added} removed={removed} changed={changed} in "
            f"{request.node.nodeid}. Write env through monkeypatch.setenv/delenv "
            "(restored automatically), or snapshot and restore os.environ "
            "explicitly (Fixes #200).",
            pytrace=False,
        )


# --- Reduced-gate announcement (Refs #87) -----------------------------------
#
# The documented local command runs with pyproject's addopts, which deselect the
# e2e marker, while CI clears the filter and adds coverage. That divergence was
# silent: a contributor could pass the reduced local run and be surprised by a
# CI failure it cannot see. These hooks make the reduction announce itself on the
# same screen — see tests/verification_gate.py for the source of truth.


# Count of e2e-marked items deselected in this process. Reset at collection
# start so a reused process reports a per-session number, not a running total.
_E2E_DESELECTED: list[int] = [0]

# Under xdist the marker filter runs in the workers, so the controller's tally
# above stays zero. Each worker sees the *whole* deselected set (filtering is
# deterministic and precedes distribution), so the controller keeps the largest
# count any worker reported — summing would multiply it by the worker count.
_WORKER_E2E_DESELECTED: list[int] = [0]


def _e2e_excluded_by_markexpr(config: pytest.Config) -> bool:
    """True when the effective marker filter excludes the e2e suite.

    Evaluated against a hypothetical item carrying only the e2e marker, so it is
    reason-accurate: a ``-k`` run that happens to drop e2e tests does not read as
    "e2e deselected by the marker filter", and ``-m e2e`` (which selects e2e) does
    not either. Falls back to a literal match on the documented reduction if the
    pinned pytest internals are unavailable.
    """
    markexpr = (config.getoption("markexpr", default="") or "").strip()
    if not markexpr:
        return False
    try:
        from _pytest.mark import Mark, MarkMatcher, _parse_expression

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            expr = _parse_expression(markexpr, "invalid marker expression")
            e2e_only = Mark(name="e2e", args=(), kwargs={})
            return not expr.evaluate(MarkMatcher.from_markers([e2e_only]))
    except Exception:
        return markexpr == "not e2e"


def pytest_deselected(items: list) -> None:
    for item in items:
        if item.get_closest_marker("e2e") is not None:
            _E2E_DESELECTED[0] += 1


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node, error) -> None:
    """Collect the worker's e2e-deselected count on the xdist controller.

    The marker filter runs inside each worker, so this controller's own
    :data:`_E2E_DESELECTED` stays zero under ``-n``. Every worker sees the whole
    deselected set, so the counts agree and the largest is the session's count;
    summing would multiply it by the worker count.
    """
    output = getattr(node, "workeroutput", None) or {}
    count = output.get("e2e_deselected")
    if isinstance(count, int) and count > _WORKER_E2E_DESELECTED[0]:
        _WORKER_E2E_DESELECTED[0] = count


def pytest_sessionfinish(session, exitstatus) -> None:
    """Publish this process's e2e-deselected count to the xdist controller."""
    config = session.config
    if hasattr(config, "workerinput") and hasattr(config, "workeroutput"):
        config.workeroutput["e2e_deselected"] = _E2E_DESELECTED[0]


def _e2e_deselected_count() -> int:
    """The number of e2e tests this session deselected, across xdist workers.

    The controller's own tally covers a serial run; the worker-reported maximum
    covers ``-n``, where the marker filter ran in the workers. Zero means
    nothing was reduced — which is exactly when the banner must stay silent.
    """
    return _E2E_DESELECTED[0] or _WORKER_E2E_DESELECTED[0]


def pytest_terminal_summary(terminalreporter, exitstatus, config) -> None:
    """Announce the reduced local gate so a passing local run cannot be mistaken
    for the CI gate (Refs #87).

    Prints only when the effective marker filter excluded e2e *and* this run
    actually deselected at least one e2e test — so it speaks for the documented
    ``pytest tests/`` local command, and stays silent for CI's ``-m ""`` full
    run, for ``-m e2e``, and for a scoped run (``pytest tests/jobs``) that
    happens to contain no e2e tests to reduce (#257).
    """
    if not _e2e_excluded_by_markexpr(config):
        return
    count = _e2e_deselected_count()
    if not count:
        return
    for line in build_notice(count).splitlines():
        terminalreporter.write_line(line)


@pytest.fixture(autouse=True)
def _guard_prepare_environment_checkout_target(request):
    """Refuse real environment preparation against the checkout (Fixes #1036)."""
    from unittest.mock import patch

    from snodo.infrastructure import environment

    repo_root = Path(__file__).resolve().parent.parent
    original = environment.prepare_environment

    def guarded_prepare_environment(
        target_dir, protocol=None, explicit_command=None,
        run_command_fn=None, shell_mcp=None,
    ):
        target = Path(target_dir).resolve()
        try:
            target.relative_to(repo_root)
            inside_checkout = True
        except ValueError:
            inside_checkout = False
        if inside_checkout:
            stubbed_runner = run_command_fn is not None or shell_mcp is not None
            disabled_command = explicit_command is not None and explicit_command.strip().lower() in ("", "none")
            if not stubbed_runner and not disabled_command:
                pytest.fail(
                    "prepare_environment targeted the test checkout in "
                    f"{request.node.nodeid}: {target}. Use an isolated project root.",
                    pytrace=False,
                )
        return original(
            target_dir, protocol=protocol, explicit_command=explicit_command,
            run_command_fn=run_command_fn, shell_mcp=shell_mcp,
        )

    with patch.object(environment, "prepare_environment", guarded_prepare_environment):
        yield
