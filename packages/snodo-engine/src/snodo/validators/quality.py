"""Quality Validator - language-agnostic post-execute validation.

FILE: snodo/validators/quality.py (Task 6.2)

Runs the repository's own test suite after execution.
Reads test_command from protocol validator tooling config.
Auto-detects language if not specified.

Input context: working_directory + branch (full repo state).
NOT artifact_paths or generated code snippets.
"""

import logging
import os
import re
import shlex
import signal
import subprocess
import tempfile
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

from snodo.compiler.models import Validator
from snodo.core.interfaces import ValidatorResult
from snodo.paths import subprocess_env_without_job_context
from snodo.validators.context import ValidatorBase
from snodo.validators.registry import _default_registry

logger = logging.getLogger(__name__)
_Popen = subprocess.Popen

# Auto-detection rules: (marker file, test command)
_DETECT_RULES = [
    ("package.json", "npm test"),
    ("pyproject.toml", "pytest"),
    ("setup.py", "pytest"),
    ("setup.cfg", "pytest"),
    ("Cargo.toml", "cargo test"),
    ("Makefile", "make test"),
    ("go.mod", "go test ./..."),
]

# Bound on the stdout/stderr excerpt surfaced in a failure message. Failure
# lines are kept first so the audit event's separate 400-character cap also
# preserves the most useful evidence.
_OUTPUT_TAIL_CHARS = 1500
_OUTPUT_FAILURE_PATTERNS = (
    re.compile(r"^.*\bFAILED\s+\S+.*$"),
    re.compile(r"^.*\bFAIL:.*$"),
    re.compile(r"^.*\berror:.*$", re.IGNORECASE),
    # Ruff and similar linters report file:line:column: CODE message.
    re.compile(r"^.*:\d+:\d+:\s+[A-Z][A-Z0-9]+\b.*$"),
)
# Error lines get priority over test-name summaries when the tail is shortened.
# Kept separate from _OUTPUT_FAILURE_PATTERNS so baseline failure comparison
# (which classifies failures by the patterns above) does not change.
_OUTPUT_ERROR_PATTERNS = (
    # Python and JavaScript exception lines: KeyError:, FileNotFoundError:,
    # AssertionError [ERR_ASSERTION]:, TypeError:, pkg.ValidationError: ...
    re.compile(
        r"^\s*(?:Uncaught\s+)?(?:[A-Za-z_$][\w$]*\.)*[A-Z][\w$]*"
        r"(?:Error|Exception)\b(?:\s*\[[^\]]+\])?(?::|$)"
    ),
    # Pytest labels each line of a failing traceback with "E ".
    re.compile(r"^E\s+\S"),
    re.compile(r"^.*\berror:.*$", re.IGNORECASE),
)

# Environment evidence that the gate itself could not run, as opposed to a
# genuine test or lint failure. Each pattern is a precise phrase (or an exit
# code reserved by SSH) so a failing test whose name merely contains a word
# like "lock" or "timeout" remains a code verdict.
_PROVIDER_QUOTA_PATTERNS = (
    re.compile(r"\b(?:exceeded|reached|hit|exhausted)\b[^\n]{0,40}\b(?:usage limits?|quota)\b"),
    re.compile(r"\b(?:usage limits?|quota)\b[^\n]{0,40}\b(?:exceeded|reached|exhausted)\b"),
    re.compile(r"\binsufficient[ _]quota\b"),
    re.compile(r"\bcredit balance is too low\b"),
)

# Pytest prints one node id per line in its failure summary.  Restricting the
# baseline rerun to these ids is important: the normal test command may be a
# large suite and a second full run would make a failing gate much more costly.
_PYTEST_FAILED_RE = re.compile(r"^FAILED\s+(\S+)", re.MULTILINE)
_BASELINE_RESULTS: dict[tuple[str, str, str], tuple[int, frozenset[str]]] = {}
_BASELINE_LOCK = threading.Lock()

# The no-op default test command shipped by every protocol template that has a
# quality validator. It is a POSIX shell command that prints a notice and exits
# zero, so a project with no tooling.test_command and no detectable marker file
# can always run its first task instead of halting on "No test command
# resolvable" (the literal `REPLACE_ME` some templates shipped reached the
# shell and exited 127).
#
# Auto-detection and `snodo init --test-command` take precedence over it: it is
# treated as "not configured", so a marker file in the tree is still picked up,
# and it is used only when neither produces anything. When the validator does
# run it, the audit record states outcome ``NO_TESTS_OUTCOME`` ("no_tests") and
# that NO tests were executed — never a pass for work that did not run (see
# ADR 031).
NOOP_TEST_COMMAND = "echo 'snodo: no test_command configured; no tests executed'"

# Values of tooling.test_command that mean "no test command has been configured
# yet" and must therefore defer to auto-detection and, failing that, to the
# no-op default above. `REPLACE_ME` is honoured for projects initialised from
# pre-fix greenfield templates; NOOP_TEST_COMMAND is the shipped default.
_PLACEHOLDER_COMMANDS = frozenset({"", "REPLACE_ME", NOOP_TEST_COMMAND})

# Audit `outcome` recorded when the configured no-op ran. Distinct from "pass"
# so an operator reading the audit trail, and the cloud counting ungated
# projects, can tell a real pass from a placeholder.
NO_TESTS_OUTCOME = "no_tests"


def _is_no_op(command: Optional[str]) -> bool:
    """Return True when *command* is the configured no-op default."""
    return (command or "").strip() == NOOP_TEST_COMMAND


def _decode(data) -> str:
    """Decode subprocess output that may be bytes (TimeoutExpired stdout/stderr)."""
    if data is None:
        return ""
    if isinstance(data, bytes):
        return data.decode("utf-8", errors="replace")
    return str(data)


class QualityValidator(ValidatorBase):
    """Post-execute validator that runs the repo's test suite."""

    DEFAULT_TIMEOUT = 300

    def __init__(
        self,
        validator_spec: Validator,
        working_directory: str = "",
    ):
        self.validator_spec = validator_spec
        self.working_directory = Path(working_directory).resolve() if working_directory else Path.cwd()
        self.validator_id = validator_spec.validator_id

    @classmethod
    def registered_type(cls) -> str:
        return "quality"

    def evaluate(self, context=None) -> ValidatorResult:
        """Run the test suite and return a ValidatorResult.

        Returns:
            ValidatorResult:
                - "pass" if tests pass (exit code 0). When the configured no-op
                  default ran (no test framework detected), the result is "pass"
                  but the audit record states "no tests executed" rather than
                  claiming "Tests passed".
                - "blocker" (error=False) if tests genuinely fail (non-zero exit)
                - "blocker" with error=True if the fault is operational (command
                  not found, not executable, timeout) — surfaced as
                  validator_error, not a judgement
        """
        # Backward-compat: old code calls evaluate() with no args
        context_working_directory = getattr(context, "working_directory", None)
        if context_working_directory:
            self.working_directory = Path(context_working_directory).resolve()

        test_command = self._resolve_test_command(context)

        timeout = self._get_timeout()

        return self._run_command(test_command, timeout, context=context)

    def _resolve_test_command(self, context=None) -> str:
        """Resolve the test command from tooling config or auto-detection.

        Precedence:
            1. the scoped module's ``tooling.test_command``;
            2. validator ``tooling.test_command`` — unless it is a placeholder
               (the shipped no-op default or the legacy ``REPLACE_ME``), which
               means "no test command configured yet";
            3. auto-detection from repository marker files;
            4. the no-op default (``NOOP_TEST_COMMAND``) — a POSIX shell
                command that prints a notice and exits zero, so a project can
                always run.

        Returns:
            A test command string. Never None.
        """
        # A module command is only considered when the task explicitly names
        # that module. An empty module tooling map falls through to the
        # protocol-level validator command.
        task = getattr(context, "task", None) if context is not None else None
        module_id = getattr(task, "module_id", None)
        protocol = getattr(context, "protocol", None) if context is not None else None
        if module_id and protocol is not None:
            module = next(
                (m for m in getattr(protocol, "modules", []) if m.module_id == module_id),
                None,
            )
            module_tooling = getattr(module, "tooling", {}) if module is not None else {}
            module_command = module_tooling.get("test_command") if module_tooling else None
            if module_command and module_command not in _PLACEHOLDER_COMMANDS:
                return module_command

        # Check protocol-level validator tooling. The no-op sentinel is not a real command:
        #    it is the shipped default, and auto-detection still takes
        #    precedence over it.
        tooling = self.validator_spec.tooling
        configured = tooling.get("test_command") if tooling else None
        if configured and configured not in _PLACEHOLDER_COMMANDS:
            return configured

        # 2. Auto-detect from project files.
        detected = self._auto_detect()
        if detected:
            return detected

        # 3. No-op default — a command that exists on a POSIX shell and exits 0.
        return NOOP_TEST_COMMAND

    def _auto_detect(self) -> Optional[str]:
        """Auto-detect test command from project marker files.

        Returns:
            Test command string, or None if no markers found.
        """
        for marker_file, command in _DETECT_RULES:
            if (self.working_directory / marker_file).exists():
                return command
        return None

    def _get_timeout(self) -> float:
        """Get timeout from tooling config or default."""
        tooling = self.validator_spec.tooling
        if tooling and tooling.get("timeout"):
            return float(tooling["timeout"])
        return self.DEFAULT_TIMEOUT

    def _resolve_commit_hash(self) -> str:
        """Resolve current git commit hash for working_directory."""
        try:
            res = subprocess.run(
                ["git", "rev-parse", "HEAD"],  # noqa: S607 - git resolved from PATH by design; argv list, no shell, fully controlled flags
                cwd=str(self.working_directory),
                capture_output=True,
                text=True,
                timeout=5,
                env=subprocess_env_without_job_context(),
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
        except Exception as e:
            logger.debug("Failed to resolve git commit hash: %s", e)
        return "uncommitted"

    def _tracked_worktree_is_clean(self) -> bool:
        """Return whether the index and tracked working-tree files match HEAD.

        ``git diff-index`` without ``--quiet``'s untracked-file counterpart
        deliberately ignores untracked test/build artifacts.
        """
        try:
            process = subprocess.Popen(
                ["git", "status", "--porcelain", "--untracked-files=no"],  # noqa: S607 - git resolved from PATH by design; argv list, fully controlled flags
                cwd=str(self.working_directory),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=subprocess_env_without_job_context(),
            )
            try:
                output, error = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                logger.debug("Timed out checking tracked worktree state")
                return False
            if process.returncode == 0:
                return not bool(output.strip())
            # No repository (or no HEAD yet): there is no commit evidence to
            # misattribute, so retain the validator's legacy non-git behavior.
            if "not a git repository" in error.lower():
                return True
            logger.debug("Failed to check tracked worktree state: %s", error)
            return False
        except Exception as e:
            logger.debug("Failed to check tracked worktree state: %s", e)
            return False

    def _verification_moved_result(self, reason: str) -> ValidatorResult:
        return ValidatorResult(
            validator_id=self.validator_id,
            severity="blocker",
            justification=f"Verification failed: {reason}",
        )

    def _audit_verification(
        self,
        context: Optional[Any],
        command: str,
        commit_hash: str,
        returncode: int,
        outcome: str,
        output_tail: str = "",
    ) -> None:
        """Append a first-class verification_executed event to audit_log.

        The audit log is taken ONLY from the validator context.  It is never
        resolved from the current working directory (Fixes #65): the code
        under test is not always the project under test, and a cwd-relative
        ``get_audit_log()`` (default ``.snodo/audit.log``) can point at an
        unrelated repository — under ``pytest -n auto`` concurrent workers
        then append to that file simultaneously, corrupt the hash chain, and
        break the next run.  A verification event without an explicit audit
        log in context is skipped, not invented from cwd.
        """
        audit_log = getattr(context, "audit_log", None) if context else None

        if audit_log and hasattr(audit_log, "append_event"):
            task_ref = ""
            session_id = ""
            if context:
                task_ref = getattr(getattr(context, "task", None), "id", "") or getattr(context, "task_id", "") or ""
                session_id = getattr(context, "job_id", "") or ""

            try:
                audit_log.append_event("verification_executed", {
                    "op": "verification_executed",
                    "command": command,
                    "commit": commit_hash,
                    "returncode": returncode,
                    "outcome": outcome,
                    "validator_id": self.validator_id,
                    "task_ref": task_ref,
                    "session_id": session_id,
                    "working_directory": str(self.working_directory),
                    "output_tail": output_tail[:400] if output_tail else "",
                })
            except Exception as e:
                logger.warning("Failed to log verification event to audit log: %s", e)

    def _inflight_task_ref(self, context: Optional[Any]) -> str:
        task_ref = getattr(context, "task_id", "") if context is not None else ""
        if not task_ref and context is not None:
            task_ref = getattr(getattr(context, "task", None), "id", "")
        return task_ref if isinstance(task_ref, str) else ""

    @contextmanager
    def _inflight_command(self, context: Optional[Any] = None):
        """Record this command in the job's in-flight store while it runs.

        Observational only: a missing job folder or any fault while writing
        the entry degrades to a no-op and never affects the check result.
        """
        job_dir = None
        call_id = ""
        try:
            from snodo.infrastructure.inflight_calls import (
                begin_call,
                end_call,
                job_dir_for,
            )

            job_ids = []
            context_job_id = getattr(context, "job_id", "") if context is not None else ""
            if isinstance(context_job_id, str) and context_job_id:
                job_ids.append(context_job_id)
            env_job_id = os.environ.get("SNODO_JOB_ID", "")
            if isinstance(env_job_id, str) and env_job_id and env_job_id not in job_ids:
                job_ids.append(env_job_id)
            for job_id in job_ids:
                job_dir = job_dir_for(job_id)
                if job_dir is not None:
                    break
            if job_dir is not None:
                call_id = uuid.uuid4().hex
                begin_call(
                    job_dir,
                    call_id,
                    f"validator:{self.validator_id}",
                    "",
                    self._inflight_task_ref(context),
                )
        except Exception as exc:
            logger.debug("Could not record in-flight quality command: %s", exc)
            job_dir = None
            call_id = ""
        try:
            yield
        finally:
            if job_dir is not None and call_id:
                try:
                    end_call(job_dir, call_id)
                except Exception as exc:
                    logger.debug("Could not end in-flight quality command: %s", exc)

    def _run_command(self, command: str, timeout: float, context: Optional[Any] = None) -> ValidatorResult:
        """Run a test command and return the result.

        Args:
            command: Shell command string to execute
            timeout: Maximum execution time in seconds
            context: Optional ValidatorContext for audit logging

        Returns:
            ValidatorResult based on exit code and evidence:
            - exit 0 → pass
            - exit 126 / 127 (or FileNotFoundError / PermissionError) → an
              operational fault (error=True), not a judgement about the work
            - any other non-zero exit → blocker (a genuine test result)
            - timeout → an operational fault (error=True)
        """
        if timeout is None or timeout <= 0:
            timeout = self.DEFAULT_TIMEOUT

        commit_hash = self._resolve_commit_hash()

        if not self._tracked_worktree_is_clean():
            reason = "tracked files were dirty before tests ran."
            self._audit_verification(context, command, commit_hash, 1, "fail", reason)
            return self._verification_moved_result(reason)

        try:
            with self._inflight_command(context):
                process = _Popen(  # noqa: S602 - command is an operator-authored shell string (tooling.test_command or auto-detect literal, e.g. "npm test" / "py.test && flake8"); compound commands require a shell. Source is the trusted protocol file (ADR 014 / #110), executed as the repo owner.
                    command,
                    shell=True,
                    cwd=str(self.working_directory),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,
                    env=subprocess_env_without_job_context(),
                )
                try:
                    stdout_bytes, stderr_bytes = process.communicate(timeout=timeout)
                except subprocess.TimeoutExpired as exc:
                    # The shell command may have spawned descendants. Kill its
                    # entire process group so they cannot outlive this gate.
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except (ProcessLookupError, OSError):
                        process.kill()
                    stdout_bytes, stderr_bytes = process.communicate()
                    raise subprocess.TimeoutExpired(
                        command, timeout, output=stdout_bytes, stderr=stderr_bytes
                    ) from exc
            stdout = _decode(stdout_bytes)
            stderr = _decode(stderr_bytes)

            if process.returncode == 0:
                final_commit = self._resolve_commit_hash()
                if final_commit != commit_hash:
                    reason = (
                        f"HEAD changed during the test run from {commit_hash} "
                        f"to {final_commit}."
                    )
                    self._audit_verification(
                        context, command, commit_hash, 1, "fail", reason
                    )
                    return self._verification_moved_result(reason)
                if _is_no_op(command):
                    # The configured no-op default ran. The task proceeds
                    # (severity "pass") but the record must not claim tests
                    # passed: no tests were executed. The `skipped` marker lets
                    # the engine surface the ungated run in normal output (a
                    # plain pass is only shown in verbose mode).
                    summary = self._extract_summary(stdout)
                    self._audit_verification(
                        context, command, commit_hash, 0, NO_TESTS_OUTCOME, summary
                    )
                    return ValidatorResult(
                        validator_id=self.validator_id,
                        severity="pass",
                        justification=(
                            "No tests executed: no test command is configured "
                            "and no test framework was detected, so the "
                            "no-op default ran. Set tooling.test_command in "
                            "the protocol's quality validator config to run "
                            "a real suite."
                        ),
                        skipped=True,
                    )
                summary = self._extract_summary(stdout)
                self._audit_verification(
                    context, command, commit_hash, 0, "pass", summary
                )
                return ValidatorResult(
                    validator_id=self.validator_id,
                    severity="pass",
                    justification=(
                        f"Tests passed: {summary}\n"
                        f"Command: {command} (exit code 0). Output excerpt:\n"
                        f"{self._output_tail(stdout, stderr)}"
                    ),
                )

            res = self._classify_failure(command, process.returncode, stdout, stderr)
            # An operational fault is not a code verdict, so there is no
            # failure to attribute to the base commit and nothing for a fix
            # coder to chase.
            if not getattr(res, "error", False):
                baseline = self._rerun_failed_tests_on_base(
                    command, stdout, stderr, context
                )
                if baseline is True:
                    # Keep the existing blocker/error vocabulary.  error=True is
                    # the existing fail-closed route that cannot be severity-capped
                    # into recovery; the justification makes clear this is not a
                    # defect introduced by the task.
                    res.error = True
                    res.justification = (
                        f"{res.justification} The same failing test(s) also fail "
                        "on the task's base commit; this failure predates the "
                        "task and is not routed to task recovery."
                    )
                elif baseline is False:
                    res.justification = (
                        f"{res.justification} The failing test(s) pass on the "
                        "task's base commit, so the failure is treated as the "
                        "task's defect. A pass on the baseline does not clear "
                        "the failure; an intermittent rerun remains blocking."
                    )
                elif baseline == "red-different":
                    res.justification = (
                        f"{res.justification} The task's base commit also fails this "
                        "gate, but with different failure evidence; this failure "
                        "remains the task's responsibility."
                    )
            outcome = "error" if getattr(res, "error", False) else "fail"
            tail = self._output_tail(stdout, stderr)
            self._audit_verification(
                context, command, commit_hash, process.returncode, outcome, tail
            )
            return res

        except FileNotFoundError:
            self._audit_verification(
                context, command, commit_hash, 127, "error", "Test command not found"
            )
            return ValidatorResult(
                validator_id=self.validator_id,
                severity="blocker",
                error=True,
                justification=(
                    f"Test command not found: '{command}'. Install the test "
                    "runner or set tooling.test_command in the protocol's "
                    "quality validator config."
                ),
            )

        except PermissionError:
            self._audit_verification(
                context, command, commit_hash, 126, "error", "Test command not executable"
            )
            return ValidatorResult(
                validator_id=self.validator_id,
                severity="blocker",
                error=True,
                justification=(
                    f"Test command is not executable: '{command}'. Check file "
                    "permissions or set tooling.test_command in the protocol's "
                    "quality validator config."
                ),
            )
        except subprocess.TimeoutExpired as e:
            tail = self._output_tail(_decode(e.stdout), _decode(e.stderr))
            timeout_note = f"Timeout after {timeout}s"
            tail = self._output_tail(tail, timeout_note)
            self._audit_verification(
                context, command, commit_hash, -1, "error", tail
            )
            return ValidatorResult(
                validator_id=self.validator_id,
                severity="blocker",
                error=True,
                justification=(
                    f"Test command timed out after {timeout}s: '{command}'. "
                    "Increase tooling.timeout or investigate why the suite "
                    f"is stalling. Output: {tail}"
                ),
            )

    def _rerun_failed_tests_on_base(
        self,
        command: str,
        stdout: str,
        stderr: str,
        context: Optional[Any],
    ) -> Optional[bool | str]:
        """Compare failed gate evidence against the task's base commit.

        Returns ``True`` when the baseline fails, ``False`` when it passes, and
        ``None`` when the command or repository cannot support this cheap
        comparison. A baseline pass is deliberately not a green result: it
        may be a flaky task run, so the original failure remains blocking.
        """
        base_ref = getattr(context, "base_ref", None) if context else None
        if not base_ref:
            return None

        output = f"{stdout or ''}\n{stderr or ''}"
        is_pytest = "pytest" in command or "py.test" in command
        if is_pytest:
            failed_tests = _PYTEST_FAILED_RE.findall(output)
            if not failed_tests:
                return None
            selectors = " ".join(shlex.quote(test) for test in dict.fromkeys(failed_tests))
            baseline_command = f"{command} {selectors}"
            task_failures = set()
        else:
            task_failures = self._failure_evidence(output)
            if not task_failures:
                return None
            baseline_command = command

        cache_key = None
        if not is_pytest:
            try:
                common_dir = subprocess.run(
                    ["git", "rev-parse", "--git-common-dir"],  # noqa: S607 - fixed git executable
                    cwd=str(self.working_directory), capture_output=True, text=True,
                    timeout=5, env=subprocess_env_without_job_context(),
                )
                repo_key = str((self.working_directory / common_dir.stdout.strip()).resolve()) if common_dir.returncode == 0 else str(self.working_directory)
            except (OSError, subprocess.SubprocessError):
                repo_key = str(self.working_directory)
            cache_key = (repo_key, str(base_ref), command)
        worktree_path = None
        try:
            with _BASELINE_LOCK:
                cached = _BASELINE_RESULTS.get(cache_key) if cache_key else None
                if cached is not None:
                    baseline_code, failures = cached
                    if is_pytest:
                        return bool(baseline_code)
                    if baseline_code == 0:
                        return False
                    return True if task_failures <= failures else "red-different"
                with tempfile.TemporaryDirectory(prefix="snodo-quality-base-") as tmp:
                    worktree_path = tmp
                    added = subprocess.run(  # noqa: S603, S607 - fixed git argv; base_ref is a validated git ref
                        ["git", "worktree", "add", "--detach", tmp, base_ref],  # noqa: S607 - fixed git executable
                        cwd=str(self.working_directory),
                        capture_output=True,
                        text=True,
                        timeout=30,
                        env=subprocess_env_without_job_context(),
                    )
                    if added.returncode != 0:
                        logger.warning("Could not create quality baseline worktree: %s", added.stderr)
                        return None
                    with self._inflight_command(context):
                        baseline = subprocess.run(  # noqa: S602 - same trusted command as the primary run
                            baseline_command,
                            shell=True,
                            cwd=tmp,
                            capture_output=True,
                            text=True,
                            timeout=self._get_timeout(),
                            env=subprocess_env_without_job_context(),
                        )
                    outcome = "fail" if baseline.returncode else "pass"
                    self._audit_verification(
                        context,
                        baseline_command,
                        base_ref,
                        baseline.returncode,
                        outcome,
                        self._output_tail(baseline.stdout, baseline.stderr),
                    )
                    if baseline.returncode in (126, 127):
                        return None
                    if cache_key and baseline.returncode not in (126, 127):
                        failures = frozenset(self._failure_evidence(
                            f"{baseline.stdout or ''}\n{baseline.stderr or ''}"
                        ))
                        _BASELINE_RESULTS[cache_key] = (baseline.returncode, failures)
                    else:
                        failures = frozenset()
                    if is_pytest:
                        return bool(baseline.returncode)
                    if baseline.returncode == 0:
                        return False
                    return True if task_failures <= failures else "red-different"
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("Could not rerun failed tests on quality baseline: %s", exc)
            return None
        finally:
            if worktree_path:
                # TemporaryDirectory removes files, but a git worktree also
                # needs its administrative entry removed from the repository.
                subprocess.run(  # noqa: S603, S607 - fixed git argv and temporary worktree path
                    ["git", "worktree", "remove", "--force", worktree_path],  # noqa: S607 - fixed git executable
                    cwd=str(self.working_directory),
                    capture_output=True,
                    text=True,
                    timeout=30,
                    env=subprocess_env_without_job_context(),
                )

    @staticmethod
    def _failure_evidence(output: str) -> set[str]:
        return {
            line.strip()
            for line in output.splitlines()
            if line.strip() and any(pattern.match(line) for pattern in _OUTPUT_FAILURE_PATTERNS)
        }

    def _classify_failure(self, command: str, returncode: int,
                          stdout: str, stderr: str) -> ValidatorResult:
        """Classify a non-zero exit as operational vs judgement, by evidence.

        Exit 126 and 127 are reserved by the shell for "command found but not
        executable" and "command not found" respectively, and are corroborated
        against the command's stderr before being treated as operational faults.
        Any other non-zero exit is a genuine test result (a judgement).
        """
        output = f"{stdout or ''}\n{stderr or ''}"

        if returncode == 127 and self._evidence_command_not_found(output):
            tail = self._output_tail(stdout, stderr)
            return ValidatorResult(
                validator_id=self.validator_id,
                severity="blocker",
                error=True,
                justification=(
                    f"Test command not found: '{command}'. Install the test "
                    "runner or set tooling.test_command in the protocol's "
                    f"quality validator config. Output: {tail}"
                ),
            )

        if returncode == 126 and self._evidence_not_executable(output):
            tail = self._output_tail(stdout, stderr)
            return ValidatorResult(
                validator_id=self.validator_id,
                severity="blocker",
                error=True,
                justification=(
                    f"Test command is not executable: '{command}'. Check file "
                    "permissions or set tooling.test_command in the protocol's "
                    f"quality validator config. Output: {tail}"
                ),
            )

        fault = self._infrastructure_fault(returncode, output)
        if fault is not None:
            tail = self._output_tail(stdout, stderr)
            return ValidatorResult(
                validator_id=self.validator_id,
                severity="blocker",
                error=True,
                justification=(
                    f"Quality gate infrastructure fault ({fault}): the gate "
                    "could not run, so this is not a verdict on the code. "
                    f"Command: '{command}' (exit {returncode}). Output: {tail}"
                ),
            )

        # A genuine test failure must carry the evidence the coder needs to fix
        # it: the bounded stdout/stderr tail, not a one-line summary.  The
        # summary collapses the failing test name, assertion and file into
        # "2 failed", which a recovery spec then relays as an invisible failure
        # the coder can only guess at (see ADR 021).
        tail = self._output_tail(stdout, stderr)
        return ValidatorResult(
            validator_id=self.validator_id,
            severity="blocker",
            justification=f"Tests failed (exit {returncode}). Output:\n{tail}",
        )

    @staticmethod
    def _infrastructure_fault(returncode: int, output: str) -> Optional[str]:
        """Name an environment fault that prevented the gate from running.

        Only the command's exit code and a precise phrase from its output are
        matched; nothing is executed and no bare word is enough. Returns the
        operator-facing fault kind, or None for a genuine code verdict.
        """
        lowered = output.lower()
        if returncode == 255 or "connection timed out" in lowered:
            return "connection to the gate host"
        if "no space left on device" in lowered:
            return "disk full"
        if ".git/index.lock" in lowered and (
            "file exists" in lowered
            or "unable to create" in lowered
            or "could not create" in lowered
            or "another git process" in lowered
        ):
            return "git lock"
        if any(pattern.search(lowered) for pattern in _PROVIDER_QUOTA_PATTERNS):
            return "provider quota"
        return None

    @staticmethod
    def _evidence_command_not_found(output: str) -> bool:
        lowered = output.lower()
        return "not found" in lowered or "command not found" in lowered

    @staticmethod
    def _evidence_not_executable(output: str) -> bool:
        lowered = output.lower()
        return "permission denied" in lowered or "is a directory" in lowered

    def _output_tail(self, stdout: str, stderr: str) -> str:
        """Keep diagnostic failure lines before a bounded end-of-output tail."""
        combined = f"{stdout or ''}\n{stderr or ''}".strip()
        if not combined:
            return "(no output)"
        if len(combined) <= _OUTPUT_TAIL_CHARS:
            return combined
        lines = combined.splitlines()
        error_lines = []
        failure_lines = []
        seen_keys = set()
        for line in lines:
            key = line.strip()
            if key in seen_keys:
                continue
            if any(pattern.match(line) for pattern in _OUTPUT_ERROR_PATTERNS):
                error_lines.append(line)
                seen_keys.add(key)
            elif any(pattern.match(line) for pattern in _OUTPUT_FAILURE_PATTERNS):
                failure_lines.append(line)
                seen_keys.add(key)
        # Error lines come first so failed-test names cannot crowd out the
        # actual error, and a repeated error line is kept only once.
        failures = error_lines + failure_lines
        if failures:
            # Reserve room for end-of-output context while retaining complete
            # diagnostic lines whenever possible.
            failure_budget = min(1200, _OUTPUT_TAIL_CHARS - 1)
            kept_failures = []
            used = 0
            for line in failures:
                separator = 1 if kept_failures else 0
                if used + separator + len(line) > failure_budget:
                    if not kept_failures:
                        kept_failures.append(line[:failure_budget])
                    break
                kept_failures.append(line)
                used += separator + len(line)
            failure_text = "\n".join(kept_failures)
            remaining = _OUTPUT_TAIL_CHARS - len(failure_text) - 1
            context_lines = []
            context_seen = set(seen_keys)
            for line in reversed(lines):
                key = line.strip()
                if key not in context_seen:
                    context_lines.append(line)
                    context_seen.add(key)
            context = "\n".join(reversed(context_lines))
            if remaining > 0 and context:
                if len(context) > remaining:
                    marker = "...\n"
                    context = marker + context[-max(0, remaining - len(marker)):]
                return f"{failure_text}\n{context}"
            return failure_text
        marker = "...\n"
        return marker + combined[-(_OUTPUT_TAIL_CHARS - len(marker)):]

    def _extract_summary(self, output: str) -> str:
        """Extract the last meaningful line from command output.

        Args:
            output: Raw command output

        Returns:
            Summary string (max 200 chars)
        """
        if not output or not output.strip():
            return "no output"

        for line in reversed(output.strip().split("\n")):
            line = line.strip()
            if line:
                return line[:200]
        return "no output"

_default_registry.register(QualityValidator.registered_type(), QualityValidator)
