"""Base coder adapter interface and exceptions.

FILE: snodo/coders/base.py

Defines the CoderAdapter ABC that all coder backends implement, plus the
InPlaceCoderAdapter base for adapters that write to the working tree
directly (opencode and similar) instead of through WorkspaceMCP.
"""

import json
import logging
import os
import re
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional

from snodo.core.interfaces import Coder, CodeArtifact, TaskSpec
from snodo.paths import get_project_local_home_rel, is_protected_workspace_path

_logger = logging.getLogger(__name__)

_ISSUE_REFERENCE = re.compile(
    r"(?:\b(?:fix(?:es|ed)?|close[sd]?|resolve[sd]?|issue)\s*#(\d+)"
    r"|https?://github\.com/[^/\s]+/[^/\s]+/issues/(\d+))",
    re.IGNORECASE,
)


def _issue_numbers(text: str) -> set[str]:
    return {
        number
        for match in _ISSUE_REFERENCE.finditer(text)
        for number in match.groups()
        if number
    }


def protected_paths_notice(
    protocol: Any = None,
    workspace: Any = None,
    declared_paths: Any = None,
) -> str:
    """Return the shared advisory naming paths the engine will refuse.

    Advisory only: the post-execution diff guard and the state-directory
    mutation guard remain the enforcement (ADR 049, ADR 058).

    Engine state and the protocol's declared paths are named as two groups: a
    protocol that declares nothing must not read as though it had (#908).
    ``protocol.protected_paths`` comes from protocol context; ``declared_paths``
    is the adapter-injected protected-path list used when that context is absent.
    """
    declared = list(dict.fromkeys([
        *(getattr(protocol, "protected_paths", None) or []),
        *(declared_paths or []),
    ]))
    state_paths = [".snodo/"]
    local_home = (
        get_project_local_home_rel(workspace) if workspace is not None else None
    )
    if local_home:
        candidate = local_home.rstrip("/") + "/"
        if candidate not in state_paths:
            state_paths.append(candidate)
    lines = [
        "## Paths the Engine Will Refuse",
        "The engine refuses changes to the paths below after your work is checked. "
        "This is a warning, not a sandbox or access restriction; files may remain "
        "readable and writable:",
        "- `.snodo/` — engine state (audit log, sessions, task records)",
    ]
    lines += [f"- `{path}` — engine state" for path in state_paths[1:]]
    if declared:
        lines += ["", "This protocol also declares these protected paths:"]
        lines += [f"- `{path}` — declared in `.snodo/protocol.yml`" for path in declared]
    else:
        lines += ["", "This protocol declares no additional protected paths."]
    return "\n".join(lines)


# CoderAdapter is the canonical name for the coder interface.
# It's an alias for the core Coder ABC to provide a clearer name
# in the adapter context while maintaining interface compatibility.
CoderAdapter = Coder


class AdapterError(Exception):
    """Base exception for adapter operations."""


class LLMCallError(AdapterError):
    """LLM API call failed."""


class CoderUnavailableError(AdapterError):
    """The execution environment cannot provide the coder it was told to run.

    A missing binary, a missing container runtime, a backend that cannot be
    started: nothing about the TASK is wrong, so this must not be folded into
    the coder-fault family that ``AdapterError`` otherwise names (an
    operator-fixable configuration halt, #195) and certainly not into a
    blocker verdict. It carries the operator's remediation — the install
    command — so the halt message names the fix instead of pointing at the
    spec, the code or the protocol.
    """

    def __init__(
        self,
        binary: str,
        remediation: str = "",
        search_path: Optional[str] = None,
        message: Optional[str] = None,
    ):
        self.binary = binary
        self.remediation = remediation or f"Install {binary} and make sure it is on PATH"
        self.search_path = search_path
        if message is not None:
            super().__init__(message)
            return
        # "Not on PATH" alone is unhelpful when the operator can see the binary
        # on THEIR PATH: the run executes in a process whose environment was
        # captured earlier (a long-running server), and naming the PATH it
        # actually searched is what turns a dead end into an actionable fact.
        detail = f"{binary} not found on PATH"
        if search_path:
            detail += f" (searched: {search_path})"
        super().__init__(f"{detail}. {self.remediation}")


class CoderTimeoutError(LLMCallError):
    """The coder was invoked but did not finish within its time budget.

    A run that ends on the clock is an operational fact about the run, not a
    finding about the code: the coder was invoked and did not finish in time,
    the same kind of thing as a coder that could not be invoked at all. The
    engine halts it under ``environment_error`` (ADR 015) — the operational-halt
    family — never as a blocker verdict about work no judge faulted.

    Subclasses :class:`LLMCallError` so the captured output tail still travels
    the same path to the record; the type is what lets the engine tell "the run
    ran out of time" from "the call failed" without parsing prose.
    """

    def __init__(
        self, message: str, timeout_seconds: Optional[int] = None,
        timeout_limit: Optional[str] = None,
    ):
        self.timeout_seconds = timeout_seconds
        self.timeout_limit = timeout_limit
        super().__init__(message)


class ParseError(AdapterError):
    """Failed to parse LLM output."""

    worded_answer_without_files = False

    @classmethod
    def worded_answer(cls, message: str) -> "ParseError":
        """A non-empty worded answer without files, not a cut-off/empty run."""
        error = cls(message)
        error.worded_answer_without_files = True
        return error


class TurnBudgetExhausted(AdapterError):
    """The coder consumed its full turn budget without submitting files.

    A bounded, anticipated outcome, not a crash: the coder ran out of turns
    before calling ``submit_files`` with a deliverable file set. Distinct from
    :class:`ParseError` (an unparseable response) so the engine can report it
    under its own halt outcome instead of masking it as ``internal_error``.
    """


class SnodoMutationError(AdapterError):
    """An in-place-writing coder modified protected .snodo/ state.

    Adapters that write to the working tree directly (opencode and similar)
    bypass WorkspaceMCP, so the .snodo/ boundary cannot be enforced at the
    tool surface. The mutation is detected by the base class after the coder
    runs and raised here; it is NOT undone — the tree is left for operator
    inspection and the engine surfaces this as a blocker halt (Fixes #52).
    """

    def __init__(self, paths: List[str]):
        self.paths = list(paths)
        super().__init__(
            "Coder modified protected .snodo/ paths: "
            + ", ".join(paths)
            + ". .snodo/ holds the protocol and governance state the agent is "
            "judged by and is not part of the coder's write surface."
        )


class InPlaceCoderAdapter(Coder, ABC):
    """Base for coders that write to the working tree in place.

    opencode and similar tools do not route file operations through
    WorkspaceMCP — they write files directly on the host, so
    ``skip_workspace_write`` is True and the .snodo/ boundary cannot be
    enforced at the tool surface (ADR 026).

    Enforcement therefore lives here, in the base class, so it holds for
    every in-place adapter and cannot be forgotten by a future one: the
    adapter snapshots .snodo/ before the coder runs and, if anything under
    it changed afterwards, raises :class:`SnodoMutationError` so the engine
    can surface a blocker halt and record the attempt in the audit trail. A
    .snodo/ mutation must never be silently absent from the artifact report
    or the audit trail.

    Subclasses implement :meth:`_implement_in_place` and must set
    ``self._workspace`` to the directory the coder writes into.
    """

    #: The coder writes to the working tree directly, not via WorkspaceMCP.
    skip_workspace_write: bool = True
    #: The coder commits its own changes; the engine does not stage them.
    skip_engine_commit: bool = True
    #: Canonical coder identifier (e.g. "agy", "opencode-cli", "opencode").
    coder_name: str

    _workspace: Path
    last_commit_reason: Optional[str] = None
    _head_before_run: Optional[str] = None
    last_report: Optional[Any] = None
    last_findings: Optional[Any] = None

    @property
    def workspace(self) -> Path:
        """The granted containment boundary (workspace or task worktree) for in-place execution."""
        return self._workspace

    @staticmethod
    def _context_value(spec: Optional[TaskSpec], key: str) -> str:
        context = spec.project_context if spec and spec.project_context else {}
        if not isinstance(context, dict):
            return ""
        value = context.get(key, "")
        return value if isinstance(value, str) else ""

    def _job_id_for(self, spec: Optional[TaskSpec]) -> str:
        """Resolve the background job id the same way for tracking and usage.

        The task context is the explicit source when present; otherwise
        SNODO_JOB_ID is the source the subprocess report directory and the
        usage tracker already use. Neither means there is no background job.
        """
        job_id = self._context_value(spec, "job_id")
        if job_id:
            return job_id
        env_job_id = os.environ.get("SNODO_JOB_ID", "")
        return env_job_id if isinstance(env_job_id, str) else ""

    def _inflight_call(self, spec: TaskSpec):
        """Context manager that records this run in the job's in-flight store.

        A foreground run has no job folder; its coder call is kept with the
        ticket's existing task state instead. Observational only: any failure
        to resolve the store degrades to a no-op, and tracking is skipped when
        a job folder sits under the workspace's .snodo/ so ADR 027's snapshot
        never sees engine bookkeeping.
        """
        from contextlib import nullcontext
        from snodo.infrastructure.inflight_calls import (
            job_dir_for,
            task_dir_for,
            track_call,
        )

        job_id = ""
        try:
            job_id = self._job_id_for(spec)
            task_ref = self._context_value(spec, "task_id")
            target_dir = None
            if job_id:
                job_dir = job_dir_for(job_id)
                if job_dir is None:
                    _logger.debug(
                        "In-flight coder call not recorded for job %s: job folder not found",
                        job_id,
                    )
                else:
                    snodo_dir = (self._workspace / ".snodo").resolve()
                    resolved = job_dir.resolve()
                    if resolved == snodo_dir or snodo_dir in resolved.parents:
                        _logger.debug(
                            "In-flight coder call not recorded for job %s: "
                            "job folder lies inside workspace .snodo",
                            job_id,
                        )
                        return nullcontext()
                    target_dir = job_dir
            if target_dir is None:
                task_dir = task_dir_for(task_ref)
                if task_dir is None:
                    return nullcontext()
                ignored = getattr(self, "_inflight_bookkeeping_dirs", None)
                if isinstance(ignored, set):
                    ignored.add(os.path.abspath(os.fspath(task_dir)))
                target_dir = task_dir
            return track_call(
                target_dir,
                "coder",
                getattr(self, "model", "") or "",
                task_ref,
            )
        except Exception as exc:
            if job_id:
                _logger.debug(
                    "In-flight coder call not recorded for job %s: %s: %s",
                    job_id,
                    type(exc).__name__,
                    str(exc).replace("\n", " "),
                )
            return nullcontext()

    def implement(self, spec: TaskSpec) -> CodeArtifact:
        """Run the coder, then refuse any .snodo/ mutation it made.

        The snapshot window is the coder call itself: the engine's own
        bookkeeping under .snodo/ (audit log, sessions, state.json) happens
        outside this window, so a change detected here is attributable to the
        coder.
        """
        self.last_commit_reason = None
        self._inflight_bookkeeping_dirs = set()
        before = self._snapshot_snodo()
        # Record HEAD before dispatch so we can diff against it afterwards.
        # This distinguishes "coder committed its work" from "coder did nothing"
        # and handles multiple commits by the coder (ADR 035, #199).
        self._head_before_run = self._record_head_before_run()
        t0 = time.perf_counter()
        try:
            with self._inflight_call(spec):
                artifact = self._implement_in_place(spec)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - t0) * 1000, 2)
            coder_name = getattr(self, "coder_name", None)
            if coder_name:
                try:
                    from snodo.infrastructure.usage_tracker import record_inplace_coder_run
                    record_inplace_coder_run(
                        coder=coder_name,
                        model=getattr(self, "model", "") or "",
                        duration_ms=duration_ms,
                        job_id=self._job_id_for(spec),
                        task_id=self._context_value(spec, "task_id"),
                        timed_out=type(exc).__name__ in {"TimeoutExpired", "CoderTimeoutError"},
                        timeout_seconds=getattr(exc, "timeout_seconds", None),
                        outcome="error",
                        error_class=type(exc).__name__,
                        usage=getattr(self, "last_usage", None),
                    )
                except Exception as record_error:
                    _logger.debug("Failed to record failed inplace coder run: %s", record_error)
            raise
        duration_ms = round((time.perf_counter() - t0) * 1000, 2)
        findings = getattr(artifact, "findings", None)
        if findings is None and hasattr(artifact, "metadata") and isinstance(artifact.metadata, dict):
            findings = artifact.metadata.get("findings")
        if findings is None and getattr(self, "last_report", None) is not None:
            findings = getattr(self.last_report, "findings", None)
        self.last_findings = findings
        changed = self._changed_snodo_paths(before)
        if changed:
            raise SnodoMutationError(sorted(changed))
        # Commit what the coder wrote so post-execute validators that review
        # ``git diff HEAD~1..HEAD`` (llm_validator / acceptance "## Code
        # Change") see THIS change, not the previous commit. Owned here, in
        # the base class, so no in-place adapter can drift (the same property
        # that made the .snodo/ guard hold automatically).
        self._commit_changes(spec)

        # Record attribution for in-place coder runs (Fixes #69).
        # In-place coders make no litellm calls, so without this attribution
        # record, runs are indistinguishable in state.json from zero-cost runs.
        #
        # Attribution is best-effort and must never break a run: by this point
        # the coder's work is already committed. A subclass that forgets to
        # declare coder_name is caught at test time by
        # test_declared_capabilities_are_present_on_every_adapter, not here at
        # the risk of turning a completed, committed run into a crash.
        coder_name = getattr(self, "coder_name", None)
        model_str = getattr(self, "model", "") or ""
        timed_out = getattr(self, "last_timed_out", False)
        timeout_seconds = getattr(self, "last_timeout_seconds", None)

        if artifact and hasattr(artifact, "metadata") and isinstance(artifact.metadata, dict):
            artifact.metadata["duration_ms"] = duration_ms
            if coder_name:
                artifact.metadata["coder"] = coder_name
            artifact.metadata["model"] = model_str
            # Which binary, specifically, produced this run. Two installations
            # of the same tool are otherwise indistinguishable afterwards, so a
            # coder bug cannot be attributed to the version that caused it
            # (Fixes #290). Absent on adapters that invoke no program.
            binary_path = getattr(self, "last_binary_path", "")
            binary_version = getattr(self, "last_binary_version", "")
            if binary_path:
                artifact.metadata["coder_binary"] = binary_path
            if binary_version:
                artifact.metadata["coder_version"] = binary_version
            if timed_out:
                artifact.metadata["timed_out"] = True
                artifact.metadata["timeout_seconds"] = timeout_seconds
                timeout_limit = getattr(self, "last_timeout_limit", None)
                if timeout_limit is not None:
                    artifact.metadata["timeout_limit"] = timeout_limit

        try:
            if coder_name:
                from snodo.infrastructure.usage_tracker import record_inplace_coder_run
                job_id = self._job_id_for(spec)
                task_id = self._context_value(spec, "task_id")
                record_inplace_coder_run(
                    coder=coder_name,
                    model=model_str,
                    duration_ms=duration_ms,
                    job_id=job_id,
                    task_id=task_id,
                    timed_out=timed_out,
                    timeout_seconds=timeout_seconds,
                    outcome="success",
                    usage=getattr(self, "last_usage", None),
                )
        except Exception as e:
            _logger.debug("Failed to record inplace coder run: %s", e)

        return artifact

    def _record_head_before_run(self) -> Optional[str]:
        """Record the current HEAD sha before running the coder.

        Returns the commit sha or None if the repo cannot be opened.
        """
        from snodo.tools.git import open_repo

        try:
            repo = open_repo(str(self._workspace))
            return repo.head.commit.hexsha
        except Exception as e:
            # None here means "no anchor", which the caller cannot distinguish
            # from a fresh repository; the git failure's type and message are
            # the diagnosis of why, so they must not vanish.
            _logger.warning(
                "Could not record HEAD before coder run (workspace=%s): %s: %s",
                self._workspace, type(e).__name__, e,
            )
            return None

    @abstractmethod
    def _implement_in_place(self, spec: TaskSpec) -> CodeArtifact:
        """Run the coder against the workspace and return its CodeArtifact."""

    def _read_changes_from_disk(self) -> list:
        """Detect changed files via git in the workspace.

        In-place coders edit files directly in the working tree, so the
        on-disk state at ``self._workspace`` is the source of truth for both
        the returned CodeArtifact and the committed review channel. Returns
        entries in the same ``{file, status}`` format ``_diff_to_artifact``
        expects.

        For external CLI coders that commit their own changes (e.g. agy with
        ``--dangerously-skip-permissions``, opencode run), the working tree
        may already be committed when this runs. If so, diff against the
        recorded HEAD sha from before the coder ran (``self._head_before_run``).
        This correctly handles: (a) coder committed its work, (b) coder made
        several commits, (c) coder did nothing (empty diff, not a false positive
        from main's last commit).
        """
        from git import GitCommandError
        from snodo.tools.git import open_repo

        try:
            repo = open_repo(str(self._workspace))
        except (GitCommandError, Exception) as exc:
            _logger.warning("git readback: cannot open repo at %s: %s", self._workspace, exc)
            return []

        changed: dict[str, str] = {}

        try:
            # Unstaged changes (modified / deleted / added in working tree)
            for d in repo.index.diff(None):
                path = d.b_path or d.a_path
                if path:
                    if is_protected_workspace_path(path, self._workspace):
                        continue
                    if d.change_type == "D":
                        changed[path] = "deleted"
                    else:
                        changed[path] = d.change_type

            # Staged changes
            for d in repo.index.diff("HEAD"):
                path = d.b_path or d.a_path
                if path and path not in changed:
                    if is_protected_workspace_path(path, self._workspace):
                        continue
                    changed[path] = d.change_type

            # Untracked files (new files the coder created)
            for path in repo.untracked_files:
                if is_protected_workspace_path(path, self._workspace):
                    continue
                changed[path] = "added"

            # If no unstaged/staged/untracked changes found, check if the
            # coder already committed (external CLI coders like agy or
            # opencode run with --dangerously-skip-permissions). Diff against
            # the recorded HEAD sha from before the coder ran to capture all
            # commits the coder made, and avoid false positives when the coder
            # did nothing.
            if not changed and self._head_before_run:
                try:
                    base_commit = repo.commit(self._head_before_run)
                    head_commit = repo.head.commit
                    # If HEAD moved since before the run, diff base..HEAD
                    if base_commit.hexsha != head_commit.hexsha:
                        for d in base_commit.diff(head_commit):
                            path = d.b_path or d.a_path
                            if path and path not in changed:
                                if is_protected_workspace_path(path, self._workspace):
                                    continue
                                if d.change_type == "D":
                                    changed[path] = "deleted"
                                else:
                                    changed[path] = d.change_type
                except (GitCommandError, ValueError):
                    # Commit lookup or diff failed - that's OK
                    pass

        except Exception as exc:
            _logger.warning("git readback: diff failed: %s", exc)
            return []

        entries = [{"file": path, "status": status} for path, status in changed.items()]

        _logger.debug("git readback: %d changed files", len(entries))
        return entries

    def _commit_changes(self, spec: Optional[TaskSpec] = None) -> None:
        """Stage + commit the working-tree changes with an explicit identity.

        In-place coders write files directly and never commit, so without
        this HEAD would not move and post-execute validators that read
        ``read_diff_between_refs -> HEAD~1..HEAD`` would review the previous
        commit — or an empty diff — instead of the produced change. Owning
        the commit here, in the base class, makes it a structural property of
        every in-place adapter: the git review channel and the returned
        CodeArtifact cannot diverge (the same reasoning that made the
        .snodo/ guard hold automatically, ADR 027).

        Non-fatal on failure — the working tree still holds the change — but
        the post-execute diff would then be empty. Failure reasons are stored in
        ``self.last_commit_reason`` for diagnostic reporting. The commit message
        identifies the task and includes coder findings when they are available.
        """
        from git import GitCommandError
        from snodo.tools.git import open_repo

        try:
            repo = open_repo(str(self._workspace))
        except Exception as exc:
            self.last_commit_reason = f"cannot_open_repo: {exc}"
            _logger.warning(
                "git readback: cannot open repo at %s: %s", self._workspace, exc
            )
            return

        # Do not name .snodo in the add pathspec: when the repository ignores
        # that directory, Git treats even an exclude pathspec as an explicit
        # request to add the ignored path and aborts the whole add. Its ignore
        # rule already keeps untracked .snodo content out of staging, while the
        # mutation guard above refuses any coder changes there.
        exclude_args = []
        try:
            local_home_rel = get_project_local_home_rel(self._workspace)
            if local_home_rel:
                rel_posix = local_home_rel.rstrip("/")
                exclude_args.extend([f":(exclude,glob)**/{rel_posix}/**", f":(exclude,glob){rel_posix}/**"])
        except Exception as exc:
            _logger.debug("Could not resolve local home for exclude: %s", exc)

        try:
            repo.git.add(
                "-A", "--",
                ".",
                *exclude_args,
                # keep coder-created virtualenvs / caches / build junk out of
                # the committed diff (else review + extract_patch see MBs of it)
                ":(exclude,glob)**/venv/**", ":(exclude,glob)**/.venv/**",
                ":(exclude,glob)**/.venv_test/**", ":(exclude,glob)**/env/**",
                ":(exclude,glob)**/__pycache__/**", ":(exclude,glob)**/*.egg-info/**",
                ":(exclude,glob)**/node_modules/**", ":(exclude,glob)**/.tox/**",
                ":(exclude,glob)**/.pytest_cache/**", ":(exclude,glob)**/.mypy_cache/**",
            )
        except GitCommandError as exc:
            self.last_commit_reason = f"git_add_failed: {exc}"
            _logger.warning("git add failed (post-validation diff may be empty): %s", exc)
            return

        # A clean index can mean either that the coder made no changes or that
        # it committed its own work. Keep the established reason value for
        # callers, but distinguish the two in operator-facing logging.
        try:
            repo.git.diff("--cached", "--quiet")
        except GitCommandError:
            pass  # rc != 0 → staged changes exist
        else:
            self.last_commit_reason = "nothing_staged"
            try:
                coder_committed = (
                    self._head_before_run is not None
                    and repo.head.commit.hexsha != self._head_before_run
                )
            except Exception:
                coder_committed = False
            if coder_committed:
                _logger.info("git add staged nothing (coder already committed its own work)")
            else:
                _logger.warning("git add staged nothing (coder produced no changes)")
            return

        try:
            # Identity via env (not repo config): the SWE-bench workspace is a
            # detached checkout with no configured git user, and per-commit
            # identity must not persist in a shared repo.
            repo.git.commit(
                "-q", "-m", self._commit_message(spec),
                env={
                    "GIT_AUTHOR_NAME": "snodo-coder",
                    "GIT_AUTHOR_EMAIL": "coder@snodo.exp",
                    "GIT_COMMITTER_NAME": "snodo-coder",
                    "GIT_COMMITTER_EMAIL": "coder@snodo.exp",
                },
            )
            self.last_commit_reason = None
        except GitCommandError as exc:
            self.last_commit_reason = f"git_commit_failed: {exc}"
            _logger.warning(
                "coder commit failed (post-validation diff may be empty): %s", exc
            )

    def _commit_message(self, spec: Optional[TaskSpec]) -> str:
        """Compose a task-identifying subject and optional findings body."""
        description = getattr(spec, "description", "") or ""
        title = ""
        for line in description.splitlines():
            candidate = line.strip().lstrip("#").strip()
            if candidate:
                title = candidate[:120]
                if len(candidate.split()) >= 3:
                    break
        subject = f"coder: {title}" if title else "coder: task"

        report = getattr(self, "last_report", None)
        findings = getattr(report, "findings", None)
        if isinstance(findings, str):
            body = findings.strip()
        elif findings:
            try:
                body = json.dumps(findings, ensure_ascii=True, indent=2, default=str)
            except (TypeError, ValueError):
                body = str(findings).strip()
        else:
            body = ""

        # An explicit task-spec reference wins over coder output. Only use a
        # reference when that source identifies exactly one distinct issue.
        spec_numbers = _issue_numbers(description)
        output_text = body
        if report is not None:
            output_text += "\n" + str(report)
        output_text += "\n" + (getattr(self, "last_output_tail", "") or "")
        output_numbers = _issue_numbers(output_text)
        numbers = spec_numbers if spec_numbers else output_numbers
        trailer = f"Fixes #{next(iter(numbers))}" if len(numbers) == 1 else ""
        message = f"{subject}\n\nFindings:\n{body}" if body else subject
        return f"{message}\n\n{trailer}" if trailer else message

    def _snapshot_snodo(self) -> Dict[str, object]:
        """Snapshot the .snodo/ directory contents under the workspace.

        Because .snodo/ is normally gitignored (snodo init ignores it), git
        readback cannot see a mutation there; a filesystem snapshot is the
        only reliable detector. Content is compared, not mtime.
        """
        root = self._workspace
        snodo_dir = root / ".snodo"
        snap: Dict[str, object] = {}
        if not snodo_dir.is_dir():
            return snap
        for path in sorted(snodo_dir.rglob("*")):
            rel = path.relative_to(root).as_posix()
            if path.is_dir():
                snap[rel] = ("dir",)
            elif path.is_file():
                try:
                    snap[rel] = (path.stat().st_size, path.read_bytes())
                except OSError:
                    snap[rel] = ("unreadable",)
        return snap

    def _is_inflight_bookkeeping(self, rel: str, dirs) -> bool:
        """Whether *rel* is the engine's own in-flight file in *dirs*."""
        if not dirs:
            return False
        try:
            path = Path(os.path.abspath(os.path.join(os.fspath(self._workspace), rel)))
        except Exception:
            return False
        name = path.name
        if name not in ("inflight.json", ".inflight.json.lock"):
            if not (name.startswith("inflight.json_") and name.endswith(".tmp")):
                return False
        return str(path.parent) in dirs

    def _changed_snodo_paths(self, before: Dict[str, object]) -> List[str]:
        """Return relative paths under .snodo/ that changed vs *before*."""
        after = self._snapshot_snodo()
        ignored = getattr(self, "_inflight_bookkeeping_dirs", ())
        return [
            rel
            for rel in set(before) | set(after)
            if before.get(rel) != after.get(rel)
            and not self._is_inflight_bookkeeping(rel, ignored)
        ]
