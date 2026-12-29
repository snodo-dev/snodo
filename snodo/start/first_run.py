"""Start the first task and say where it stands and what happened.

The starter submits one ordinary background job and remembers its id in
``start.json``.  The reader turns the job's recorded state, task records and
audit log into plain screen data: five stages for the current try and, once
the job has ended, the outcome with every check that sent work back, whether
the work was merged and the change as a diff.

Everything is read from what snodo already records.  Missing or half-written
records are skipped, never guessed.  No function prints, and results carry no
prompt text, key or absolute path.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from snodo.start.memory import StartMemory, load_start, save_start

__all__ = [
    "Check",
    "Diff",
    "FINISHED",
    "GOING_ON",
    "Outcome",
    "Progress",
    "STILL_TO_COME",
    "Stage",
    "StartResult",
    "TryOutcome",
    "first_run_outcome",
    "first_run_progress",
    "outcome",
    "progress",
    "read_outcome",
    "read_progress",
    "start",
    "start_first_task",
]

#: The three screen words a stage may show.  They are never persisted.
FINISHED = "finished"
GOING_ON = "going on"
STILL_TO_COME = "still to come"

_TERMINAL_STATUSES = {"completed", "failed", "cancelled", "unmerged"}
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_SENTENCE_END_RE = re.compile(r"[.!?](?=\s|$)")
_UNIX_ABS_PATH_RE = re.compile(r"(?<![\w:/])/(?:[A-Za-z0-9._~-]+/)*[A-Za-z0-9._~-]+")
_WINDOWS_ABS_PATH_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:\\(?:[^\\\s\"'`<>|]+\\)*[^\\\s\"'`<>|]+")
_SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{8,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{8,}"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{8,}=*"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password)\s*[:=]\s*[^\s,;]+"),
)


@dataclass(frozen=True)
class StartResult:
    """What happened when the first task was asked to start."""

    started: bool
    job_id: str | None = None
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.started

    @property
    def refused(self) -> bool:
        return not self.started


@dataclass(frozen=True)
class Stage:
    """One of the five first-run stages, with its screen word and short fact."""

    id: str
    title: str
    state: str
    fact: str = ""

    @property
    def status(self) -> str:
        """Alias for the screen word shown in :attr:`state`."""
        return self.state

    @property
    def done(self) -> bool:
        return self.state == FINISHED


@dataclass(frozen=True)
class Progress:
    """Where the current try of the first task stands."""

    job_id: str
    task_id: str
    try_number: int
    stages: tuple[Stage, ...]
    try_count: int = 1
    ended: bool = False

    @property
    def current_try(self) -> int:
        return self.try_number

    @property
    def try_label(self) -> str:
        if self.try_number == 1:
            return "First try"
        if self.try_number == 2:
            return "Second try"
        return f"Try {self.try_number}"

    @property
    def current_stage(self) -> Stage | None:
        for stage in self.stages:
            if stage.state == GOING_ON:
                return stage
        return None


@dataclass(frozen=True)
class Check:
    """A check that said no, with its name and its own shortened words."""

    name: str
    said: str


@dataclass(frozen=True)
class TryOutcome:
    """One try of the task and the checks that sent it back."""

    number: int
    checks: tuple[Check, ...] = ()

    @property
    def sent_back(self) -> bool:
        return bool(self.checks)


@dataclass(frozen=True)
class Diff:
    """The task's change, shortened when long, and the full-view command."""

    patch: str
    stat: str = ""
    truncated: bool = False
    command: str = ""


@dataclass(frozen=True)
class Outcome:
    """What happened to the first task once its job has ended."""

    ended: bool
    headline: str
    tries: tuple[TryOutcome, ...] = ()
    merged: bool = False
    merged_into: str | None = None
    diff: Diff | None = None
    next_command: str | None = None
    reason: str | None = None

    @property
    def branch(self) -> str | None:
        """The branch the work was merged into, when it was merged."""
        return self.merged_into

    @property
    def next_step(self) -> str | None:
        """Alias for the command to type next."""
        return self.next_command


@dataclass(frozen=True)
class _Event:
    event_type: str
    data: dict[str, Any]
    timestamp: Any = None


def _home(home: str | Path | None) -> Path | None:
    return None if home is None else Path(home).expanduser()


def _read_json(path: Path) -> dict[str, Any] | None:
    """Read a JSON object, or None when the file is missing or half written."""
    try:
        text = path.read_text(encoding="utf-8")
        value = json.loads(text)
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _safe_job_id(job_id: Any) -> bool:
    return (
        isinstance(job_id, str)
        and bool(job_id)
        and job_id not in (".", "..")
        and "/" not in job_id
        and "\\" not in job_id
        and bool(_JOB_ID_RE.fullmatch(job_id))
    )


def _job_ended(state: dict[str, Any] | None) -> bool:
    if not isinstance(state, dict):
        return False
    status = state.get("status")
    if status in _TERMINAL_STATUSES:
        return True
    return (
        state.get("completed_at") is not None
        and status not in ("queued", "running", None)
    )


def _same_project(recorded: Any, project: Path) -> bool:
    if not isinstance(recorded, str) or not recorded.strip():
        return False
    try:
        return Path(recorded).expanduser().resolve() == project.resolve()
    except (OSError, RuntimeError):
        return Path(recorded).expanduser() == project


def _strip_known_root(text: str, project_root: str | Path | None) -> str:
    if not project_root:
        return text
    try:
        roots = {str(Path(project_root).expanduser()), str(Path(project_root).expanduser().resolve())}
    except (OSError, RuntimeError):
        roots = {str(Path(project_root).expanduser())}
    for root in sorted((value for value in roots if len(value) > 1), key=len, reverse=True):
        text = text.replace(root.rstrip("/") + "/", "")
        text = text.replace(root.rstrip("/"), ".")
    return text


def _basename(value: str) -> str:
    name = value.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
    return name or "file"


def _clean_text(
    value: Any,
    project_root: str | Path | None = None,
    *,
    limit: int | None = None,
) -> str:
    """Flatten recorded words and remove keys and absolute paths."""
    if value is None:
        return ""
    text = str(value)
    text = _strip_known_root(text, project_root)
    text = _UNIX_ABS_PATH_RE.sub(lambda match: _basename(match.group(0)), text)
    text = _WINDOWS_ABS_PATH_RE.sub(lambda match: _basename(match.group(0)), text)
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("[hidden]", text)
    text = re.sub(r"\s+", " ", text).strip()
    if limit is not None:
        text = _shorten_sentence(text, limit)
    return text


def _shorten_sentence(text: str, limit: int = 220) -> str:
    """Shorten at a sentence end when possible, otherwise at a word boundary."""
    text = re.sub(r"\s+", " ", text).strip()
    if limit <= 0 or len(text) <= limit:
        return text
    ends = [match.end() for match in _SENTENCE_END_RE.finditer(text) if match.end() <= limit]
    if ends:
        return text[: ends[-1]].strip()
    cut = text[:limit].rstrip()
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:") + "…"


def _read_audit_events(project_root: Path) -> list[_Event]:
    """Read audit lines oldest first, skipping broken or half-written ones."""
    audit_dir = project_root / ".snodo"
    try:
        entries = list(audit_dir.iterdir())
    except OSError:
        entries = []
    rotated = sorted(
        (
            path for path in entries
            if path.is_file()
            and (path.name.startswith("audit.log-") or path.name.startswith("audit.log."))
        ),
        key=lambda path: path.name,
    )
    current = audit_dir / "audit.log"
    paths = [*rotated, current]
    events: list[_Event] = []
    for path in paths:
        try:
            stream = path.open("rb")
        except OSError:
            continue
        with stream:
            for raw_line in stream:
                try:
                    line = raw_line.decode("utf-8").strip()
                except UnicodeDecodeError:
                    continue
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except (json.JSONDecodeError, TypeError, ValueError):
                    continue
                if not isinstance(record, dict):
                    continue
                event_type = record.get("event_type")
                if not isinstance(event_type, str) or not event_type:
                    continue
                data = record.get("data")
                events.append(
                    _Event(
                        event_type=event_type,
                        data=data if isinstance(data, dict) else {},
                        timestamp=record.get("timestamp"),
                    )
                )
    return events


def _event_task_ref(data: dict[str, Any]) -> str:
    for key in ("task_ref", "task_id", "task"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _try_number(root_task_id: str, task_id: str | None) -> int | None:
    if not isinstance(task_id, str) or not task_id:
        return None
    if not root_task_id or task_id == root_task_id:
        return 1 if task_id == root_task_id else None
    match = re.fullmatch(re.escape(root_task_id) + r"_fix_(\d+)", task_id)
    if match:
        return int(match.group(1)) + 1
    return None


def _root_task_id(
    project_root: Path,
    job_id: str,
    task: dict[str, Any],
    events: list[_Event],
) -> str:
    for key in ("task_id", "retry_task_id", "retry"):
        value = task.get(key)
        if isinstance(value, str) and value:
            return value
    description = task.get("description")
    if isinstance(description, str) and description.strip():
        derive_task_id = None
        try:
            from snodo.paths import derive_task_id
        except Exception:
            derive_task_id = None
        if derive_task_id is not None:
            try:
                return derive_task_id(description)
            except Exception:
                derive_task_id = None
    for event in events:
        if event.data.get("job_id") == job_id:
            ref = _event_task_ref(event.data)
            if ref:
                return ref
    tasks_dir = project_root / ".snodo" / "tasks"
    try:
        entries = list(tasks_dir.iterdir())
    except OSError:
        entries = []
    for entry in entries:
        if not entry.is_dir():
            continue
        state = _read_json(entry / "state.json") or {}
        if state.get("job_id") == job_id:
            return entry.name
    return job_id


def _discover_tries(project_root: Path, root_task_id: str, events: list[_Event]) -> list[str]:
    found: dict[int, str] = {}
    if root_task_id:
        found[1] = root_task_id

    def add(candidate: Any) -> None:
        if not isinstance(candidate, str) or not candidate:
            return
        number = _try_number(root_task_id, candidate)
        if number is not None and number not in found:
            found[number] = candidate

    for event in events:
        add(_event_task_ref(event.data))
        add(event.data.get("parent_ref"))

    if root_task_id:
        rows: list[Any] = []
        try:
            from snodo.task_runs import task_runs

            rows = task_runs(str(project_root), root_task_id)
        except Exception:
            rows = []
        for row in rows:
            if isinstance(row, dict):
                add(row.get("task_id"))

    tasks_dir = project_root / ".snodo" / "tasks"
    try:
        entries = list(tasks_dir.iterdir())
    except OSError:
        entries = []
    for entry in entries:
        if entry.is_dir():
            add(entry.name)
    return [found[number] for number in sorted(found)]


def _failing_results(data: dict[str, Any]) -> list[dict[str, Any]]:
    results = data.get("results")
    if not isinstance(results, list):
        return []
    failing: list[dict[str, Any]] = []
    for result in results:
        if not isinstance(result, dict):
            continue
        if result.get("error") is True:
            failing.append(result)
            continue
        severity = result.get("severity")
        if not isinstance(severity, str) or not severity.strip():
            continue
        if severity.strip().lower() in ("pass", "passed", "ok", "skipped"):
            continue
        failing.append(result)
    return failing


def _check_from_result(result: dict[str, Any], project_root: str | Path | None) -> Check:
    name = result.get("validator_id") or result.get("name") or "check"
    said = result.get("justification") or result.get("message") or ""
    return Check(
        name=_clean_text(name, project_root, limit=60) or "check",
        said=_shorten_sentence(_clean_text(said, project_root), 220),
    )


def _result_passed(result: dict[str, Any]) -> bool:
    severity = result.get("severity")
    if not isinstance(severity, str):
        return not bool(result.get("error"))
    return severity.strip().lower() in ("pass", "passed", "ok")


def _validate_passed(data: dict[str, Any]) -> bool:
    outcome = str(data.get("outcome") or "").strip().lower()
    if outcome in ("passed", "pass", "ok"):
        return True
    if outcome in ("blocked", "escalated", "recovery", "failed", "fail"):
        return False
    return not _failing_results(data)


def _looks_like_test_check(name: str) -> bool:
    lowered = name.strip().lower()
    return (
        lowered in ("quality", "tests", "test", "test_runner", "verification")
        or "test" in lowered
        or "quality" in lowered
    )


def _looks_like_acceptance_check(name: str) -> bool:
    lowered = name.strip().lower()
    return lowered == "acceptance" or "acceptance" in lowered


def _result_name(result: dict[str, Any]) -> str:
    name = result.get("validator_id") or result.get("name")
    return name if isinstance(name, str) else ""


def _pick_test_result(results: list[Any]) -> dict[str, Any] | None:
    for result in results:
        if isinstance(result, dict) and _looks_like_test_check(_result_name(result)):
            return result
    return None


def _pick_acceptance_result(results: list[Any]) -> dict[str, Any] | None:
    for result in results:
        if isinstance(result, dict) and _looks_like_acceptance_check(_result_name(result)):
            return result
    for result in results:
        if isinstance(result, dict) and not _looks_like_test_check(_result_name(result)):
            return result
    return None


def _changed_files_fact(
    data: dict[str, Any],
    project_root: str | Path | None,
) -> str:
    artifacts = data.get("artifacts")
    if not isinstance(artifacts, list):
        artifacts = data.get("files")
    if isinstance(artifacts, list):
        names: list[str] = []
        for item in artifacts:
            if isinstance(item, str) and item.strip():
                cleaned = _clean_text(item, project_root, limit=80)
                if cleaned and cleaned not in names:
                    names.append(cleaned)
        if names:
            shown = ", ".join(names[:3])
            extra = len(names) - 3
            fact = f"changed {shown}" + (f" and {extra} more" if extra > 0 else "")
            return _shorten_sentence(fact, 140)
    count = data.get("files_changed")
    if not isinstance(count, (int, float)) or isinstance(count, bool):
        count = data.get("artifacts_count")
    if isinstance(count, (int, float)) and not isinstance(count, bool) and count > 0:
        whole = int(count)
        return "1 file changed" if whole == 1 else f"{whole} files changed"
    return ""


def _result_fact(
    result: dict[str, Any],
    project_root: str | Path | None,
    *,
    pass_word: str,
) -> str:
    if _result_passed(result):
        return pass_word
    check = _check_from_result(result, project_root)
    if check.said:
        return _shorten_sentence(f"{check.name}: {check.said}", 140)
    return f"{check.name} said no"


def _merged_target(project_root: Path, data: dict[str, Any]) -> str | None:
    for key in ("target_branch", "merged_into", "into", "base_branch", "target_ref"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return _clean_text(value, project_root, limit=80)
    try:
        from snodo.tools.git import resolve_base_branch

        branch = resolve_base_branch(str(project_root))
    except Exception:
        return None
    if isinstance(branch, str) and branch.strip():
        return _clean_text(branch, project_root, limit=80)
    return None


def _events_for_try(events: list[_Event], task_id: str) -> list[_Event]:
    return [event for event in events if _event_task_ref(event.data) == task_id]


def _stage_rows(
    project_root: Path,
    try_id: str,
    try_events: list[_Event],
    job_state: dict[str, Any],
    ended: bool,
) -> tuple[Stage, ...]:
    pre_events = [
        event for event in try_events
        if event.event_type == "validate"
        and str(event.data.get("phase") or "").lower() == "pre_execute"
    ]
    dispatches = [event for event in try_events if event.event_type == "dispatch"]
    verifications = [event for event in try_events if event.event_type == "verification_executed"]
    posts = [
        event for event in try_events
        if event.event_type == "validate"
        and str(event.data.get("phase") or "").lower() == "post_execute"
    ]
    completes = [event for event in try_events if event.event_type == "task_complete"]
    halts = [event for event in try_events if event.event_type == "halt"]
    merged_events = [event for event in try_events if event.event_type == "task_merged"]
    unmerged_events = [event for event in try_events if event.event_type == "task_unmerged"]

    states: list[str] = [STILL_TO_COME] * 5
    facts: list[str] = [""] * 5

    # 1. Checks before coding.
    pre_passed = False
    if pre_events:
        pre_data = pre_events[-1].data
        failed = _failing_results(pre_data)
        pre_passed = _validate_passed(pre_data) and not failed
        states[0] = FINISHED
        if pre_passed:
            facts[0] = "checks passed"
        elif failed:
            check = _check_from_result(failed[0], project_root)
            facts[0] = (
                _shorten_sentence(f"{check.name}: {check.said}", 140)
                if check.said
                else f"{check.name} said no"
            )
        else:
            facts[0] = "checks did not pass"
    elif not ended:
        states[0] = GOING_ON

    # 2. Writing the code.
    if dispatches:
        states[1] = FINISHED
        dispatch_data = dispatches[-1].data
        complete_data = completes[-1].data if completes else {}
        fact = _changed_files_fact(complete_data, project_root) or _changed_files_fact(
            dispatch_data, project_root
        )
        facts[1] = fact
    elif pre_passed and not ended:
        states[1] = GOING_ON
    elif pre_passed and ended and halts:
        states[1] = FINISHED
        halt_reason = _clean_text(halts[-1].data.get("reason"), project_root, limit=140)
        if halt_reason:
            facts[1] = halt_reason

    # 3. Running the tests.
    post_data = posts[-1].data if posts else None
    post_results = post_data.get("results") if isinstance(post_data, dict) else []
    if not isinstance(post_results, list):
        post_results = []
    test_result = _pick_test_result(post_results)
    verification = verifications[-1].data if verifications else None
    if verification is not None or post_data is not None:
        states[2] = FINISHED
        if verification is not None:
            outcome = str(verification.get("outcome") or "").strip().lower()
            command = _clean_text(verification.get("command"), project_root, limit=80)
            if outcome in ("pass", "passed", "ok"):
                facts[2] = _shorten_sentence(
                    "tests passed" + (f" ({command})" if command else ""), 140
                )
            elif outcome in ("no_tests", "no-tests", "no tests", "no_tests_executed"):
                facts[2] = "no tests were run"
            elif outcome:
                facts[2] = _shorten_sentence(
                    "tests failed" + (f" ({command})" if command else ""), 140
                )
            elif command:
                facts[2] = _shorten_sentence(f"ran {command}", 140)
        elif test_result is not None:
            facts[2] = _result_fact(test_result, project_root, pass_word="tests passed")
    elif states[1] == FINISHED and not ended:
        states[2] = GOING_ON

    # 4. Checking it against the task.
    acceptance_result = _pick_acceptance_result(post_results) if post_results else None
    if post_data is not None:
        states[3] = FINISHED
        if acceptance_result is not None:
            facts[3] = _result_fact(
                acceptance_result, project_root, pass_word="the task was met"
            )
    elif states[2] == FINISHED and not ended:
        states[3] = GOING_ON

    # 5. Merging.
    if merged_events:
        states[4] = FINISHED
        target = _merged_target(project_root, merged_events[-1].data)
        facts[4] = f"merged into {target}" if target else "merged"
    elif unmerged_events:
        states[4] = FINISHED
        facts[4] = "not merged"
    else:
        reached_merge = bool(completes) or (
            post_data is not None and _validate_passed(post_data)
        )
        if reached_merge:
            states[4] = FINISHED if ended else GOING_ON
            if ended:
                facts[4] = "not merged"
        elif post_data is not None and not _validate_passed(post_data):
            # A check sent it back or stopped it: the merge stage never began.
            states[4] = STILL_TO_COME

    titles = (
        ("checks", "Checks before coding"),
        ("code", "Writing the code"),
        ("tests", "Running the tests"),
        ("acceptance", "Checking it against the task"),
        ("merge", "Merging"),
    )
    return tuple(
        Stage(id=stage_id, title=title, state=states[index], fact=facts[index])
        for index, (stage_id, title) in enumerate(titles)
    )


def _blank_stages() -> tuple[Stage, ...]:
    titles = (
        ("checks", "Checks before coding"),
        ("code", "Writing the code"),
        ("tests", "Running the tests"),
        ("acceptance", "Checking it against the task"),
        ("merge", "Merging"),
    )
    return tuple(
        Stage(id=stage_id, title=title, state=STILL_TO_COME)
        for stage_id, title in titles
    )


def _start_failure_reason(exc: Exception, project_root: Path) -> str:
    message = str(exc).strip()
    message = message.removeprefix("Cannot submit job:").strip()
    message = _clean_text(message, project_root, limit=180)
    if not message:
        return "The first task could not be started."
    return f"The first task could not be started: {message}"


def start_first_task(
    project: str | Path,
    task: str,
    home: str | Path | None = None,
) -> StartResult:
    """Start one background job for *task* and remember its id.

    A second start while the remembered job is still running is refused with
    the running job's id.  Nothing is printed.
    """
    project_path = Path(project).expanduser()
    task_text = task if isinstance(task, str) else str(task or "")
    memory = load_start(_home(home))

    if not task_text.strip():
        return StartResult(started=False, reason="The task has no words.")
    try:
        is_project = project_path.is_dir() and (project_path / ".snodo").is_dir()
    except OSError:
        is_project = False
    if not is_project:
        return StartResult(started=False, reason="This folder is not a snodo project yet.")
    if not (project_path / ".snodo" / "protocol.yml").is_file():
        return StartResult(
            started=False,
            reason="This project has no house rules yet. Run snodo init first.",
        )

    if (
        memory.job
        and _safe_job_id(memory.job)
        and _same_project(memory.project, project_path)
    ):
        job_dir = project_path / ".snodo" / "jobs" / memory.job
        state = _read_json(job_dir / "state.json")
        if state is None and job_dir.is_dir():
            return StartResult(
                started=False,
                job_id=memory.job,
                reason="The first task is still running.",
            )
        if state is not None and not _job_ended(state):
            return StartResult(
                started=False,
                job_id=memory.job,
                reason="The first task is still running.",
            )

    mode = "producer"
    try:
        from snodo.infrastructure.state import read_state

        state = read_state(str(project_path))
    except Exception:
        state = None
    current_mode = getattr(state, "current_mode", None) if state is not None else None
    if isinstance(current_mode, str) and current_mode.strip():
        mode = current_mode

    model: str | None = None
    coder: str | None = None
    try:
        from snodo.config import ConfigManager

        manager = ConfigManager(config_dir=_home(home))
        model = manager.get_coder_model()
    except Exception:
        model = None
    if isinstance(model, str) and model.strip():
        model = model.strip()
        try:
            from snodo.coders import resolve_coder_name

            coder = resolve_coder_name(model=model)
        except Exception:
            coder = None
    else:
        model = None

    task_args: dict[str, Any] = {
        "description": task_text,
        "protocol": ".snodo/protocol.yml",
        "mode": mode,
        "mock": False,
        "verbose": False,
        "from_pr": None,
        "cwd": str(project_path),
    }
    if model:
        task_args["model"] = model
    if coder:
        task_args["coder"] = coder

    try:
        from snodo.jobs import JobManager

        job_id = JobManager(str(project_path)).submit(task_args)
    except Exception as exc:
        return StartResult(
            started=False,
            reason=_start_failure_reason(exc, project_path),
        )
    if not isinstance(job_id, str) or not job_id:
        return StartResult(started=False, reason="The first task could not be started.")

    try:
        remembered_project = str(project_path.resolve())
    except (OSError, RuntimeError):
        remembered_project = str(project_path)
    save_start(
        StartMemory(
            project=remembered_project,
            starter=memory.starter,
            job=job_id,
            models_checked_at=memory.models_checked_at,
            models_fingerprint=memory.models_fingerprint,
        ),
        _home(home),
    )
    return StartResult(started=True, job_id=job_id)


def first_run_progress(
    project: str | Path,
    job_id: str | None = None,
    home: str | Path | None = None,
) -> Progress:
    """Return the five stages of the first task's current try."""
    project_root = Path(project).expanduser()
    memory = load_start(_home(home))
    if job_id is None:
        job_id = memory.job
    if not job_id or not _safe_job_id(job_id):
        return Progress(
            job_id="",
            task_id="",
            try_number=1,
            stages=_blank_stages(),
            try_count=0,
            ended=False,
        )

    job_dir = project_root / ".snodo" / "jobs" / job_id
    state = _read_json(job_dir / "state.json") or {}
    task = _read_json(job_dir / "task.json") or {}
    events = _read_audit_events(project_root)
    root_task_id = _root_task_id(project_root, job_id, task, events)
    tries = _discover_tries(project_root, root_task_id, events) or [root_task_id]
    current_task_id = tries[-1]
    try_number = _try_number(root_task_id, current_task_id) or 1
    ended = _job_ended(state)
    try_events = _events_for_try(events, current_task_id)
    stages = _stage_rows(project_root, current_task_id, try_events, state, ended)
    return Progress(
        job_id=job_id,
        task_id=root_task_id,
        try_number=try_number,
        stages=stages,
        try_count=len(tries),
        ended=ended,
    )


def _fallback_checks(
    project_root: Path,
    try_id: str,
    job_state: dict[str, Any],
) -> list[Check]:
    checks: list[Check] = []

    def add_from_payload(payload: Any) -> None:
        if not isinstance(payload, dict):
            return
        halt = payload.get("halt")
        if not isinstance(halt, dict) or halt.get("task_id") != try_id:
            return
        results = halt.get("validator_results")
        if not isinstance(results, list):
            return
        for result in _failing_results({"results": results}):
            checks.append(_check_from_result(result, project_root))

    add_from_payload(job_state)
    task_dir = project_root / ".snodo" / "tasks" / try_id
    task_state = _read_json(task_dir / "state.json")
    if task_state is not None:
        add_from_payload(task_state)
    attempts_dir = task_dir / "attempts"
    try:
        attempts = sorted(attempts_dir.glob("*.json"))
    except OSError:
        attempts = []
    for attempt in attempts:
        record = _read_json(attempt)
        if record is not None:
            add_from_payload(record)
    return checks


def _try_checks(
    project_root: Path,
    try_id: str,
    try_events: list[_Event],
    job_state: dict[str, Any],
) -> tuple[Check, ...]:
    checks: list[Check] = []
    for event in try_events:
        if event.event_type != "validate":
            continue
        for result in _failing_results(event.data):
            checks.append(_check_from_result(result, project_root))
    if not checks:
        checks.extend(_fallback_checks(project_root, try_id, job_state))

    unique: list[Check] = []
    seen: set[tuple[str, str]] = set()
    for check in checks:
        key = (check.name, check.said)
        if key in seen:
            continue
        seen.add(key)
        unique.append(check)
    return tuple(unique)


def _not_done_reason(
    project_root: Path,
    state: dict[str, Any],
    tries: tuple[TryOutcome, ...],
    events: list[_Event],
    unmerged_event: _Event | None,
) -> str:
    if unmerged_event is not None:
        reason = _clean_text(unmerged_event.data.get("reason"), project_root, limit=220)
        if reason:
            return reason

    if tries:
        last_checks = tries[-1].checks
        if last_checks:
            parts: list[str] = []
            for check in last_checks:
                if check.said:
                    parts.append(f"{check.name}: {check.said}")
                else:
                    parts.append(f"{check.name} said no")
            return _shorten_sentence("; ".join(parts), 220)

    status = state.get("status")
    error = _clean_text(state.get("error"), project_root, limit=220)
    if status == "failed" and error:
        return error.removeprefix("Job wrapper error: ").strip()

    halt_reason = ""
    halt = state.get("halt")
    if isinstance(halt, dict):
        halt_reason = _clean_text(halt.get("reason"), project_root, limit=220)
    if not halt_reason:
        for event in reversed(events):
            if event.event_type == "halt":
                halt_reason = _clean_text(event.data.get("reason"), project_root, limit=220)
                if halt_reason:
                    break
    if halt_reason and halt_reason not in ("blocker",):
        return halt_reason

    if status == "cancelled":
        return "The run was stopped."
    if status == "unmerged":
        return "The work was not merged."
    if status == "completed":
        return "The work was not merged."
    if status == "failed" and error:
        return error
    if error:
        return error
    if status == "failed":
        return "The run failed."
    return "The task did not finish."


def _read_diff(
    project_root: Path,
    try_id: str,
    branch: str | None,
    halt_entry: dict[str, Any] | None,
    max_lines: int,
) -> Diff | None:
    try:
        from snodo.cli.commands.task_diff import task_diff
    except Exception:
        return None
    failure_entry = {"branch": branch} if branch else {}
    try:
        payload = task_diff(
            str(project_root),
            try_id,
            failure_entry,
            halt_entry if isinstance(halt_entry, dict) else {},
            max_lines,
        )
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("message"):
        return None
    patch = payload.get("patch")
    stat = payload.get("stat")
    if not isinstance(patch, str):
        patch = ""
    if not isinstance(stat, str):
        stat = ""
    if not patch and not stat:
        return None
    patch = _strip_known_root(patch, project_root)
    stat = _strip_known_root(stat, project_root)
    return Diff(
        patch=patch,
        stat=stat,
        truncated=bool(payload.get("truncated")),
        command=f"snodo task show {try_id} --diff --max-diff-lines 0",
    )


def first_run_outcome(
    project: str | Path,
    job_id: str | None = None,
    home: str | Path | None = None,
    max_diff_lines: int = 80,
) -> Outcome:
    """Return the outcome of the first task once its job has ended."""
    project_root = Path(project).expanduser()
    memory = load_start(_home(home))
    if job_id is None:
        job_id = memory.job
    if not job_id or not _safe_job_id(job_id):
        return Outcome(ended=False, headline="")

    job_dir = project_root / ".snodo" / "jobs" / job_id
    state = _read_json(job_dir / "state.json") or {}
    task = _read_json(job_dir / "task.json") or {}
    events = _read_audit_events(project_root)
    root_task_id = _root_task_id(project_root, job_id, task, events)
    try_ids = _discover_tries(project_root, root_task_id, events) or [root_task_id]

    try_rows: list[TryOutcome] = []
    for try_id in try_ids:
        number = _try_number(root_task_id, try_id) or 1
        checks = _try_checks(
            project_root,
            try_id,
            _events_for_try(events, try_id),
            state,
        )
        try_rows.append(TryOutcome(number=number, checks=checks))
    tries = tuple(try_rows)

    merged_events = [
        event for event in events
        if event.event_type == "task_merged"
        and _try_number(root_task_id, _event_task_ref(event.data)) is not None
    ]
    unmerged_events = [
        event for event in events
        if event.event_type == "task_unmerged"
        and _try_number(root_task_id, _event_task_ref(event.data)) is not None
    ]
    merged_event = merged_events[-1] if merged_events else None
    unmerged_event = unmerged_events[-1] if unmerged_events else None
    ended = _job_ended(state) or merged_event is not None

    merged = merged_event is not None
    merged_into: str | None = None
    merged_try_number = 0
    if merged_event is not None:
        merged_into = _merged_target(project_root, merged_event.data)
        merged_try_number = _try_number(
            root_task_id, _event_task_ref(merged_event.data)
        ) or 1

    reason: str | None = None
    headline = ""
    next_command: str | None = None
    if merged:
        if merged_try_number <= 1:
            headline = "Done on the first try"
        else:
            headline = f"Done on try number {merged_try_number}"
    elif ended:
        reason = _not_done_reason(project_root, state, tries, events, unmerged_event)
        headline = f"Not done: {reason}" if reason else "Not done"
        next_command = "snodo start"

    diff_try_id = try_ids[-1]
    diff_branch: str | None = None
    if merged_event is not None:
        merged_ref = _event_task_ref(merged_event.data)
        if merged_ref in try_ids:
            diff_try_id = merged_ref
        branch_value = merged_event.data.get("branch")
        if isinstance(branch_value, str) and branch_value.strip():
            diff_branch = branch_value.strip()
    if diff_branch is None and unmerged_event is not None:
        branch_value = unmerged_event.data.get("branch")
        if isinstance(branch_value, str) and branch_value.strip():
            diff_branch = branch_value.strip()
    if diff_branch is None:
        task_state = _read_json(
            project_root / ".snodo" / "tasks" / diff_try_id / "state.json"
        ) or {}
        for key in ("branch", "delivered_branch"):
            value = task_state.get(key)
            if isinstance(value, str) and value.strip():
                diff_branch = value.strip()
                break

    halt_entry: dict[str, Any] = {}
    task_state = _read_json(
        project_root / ".snodo" / "tasks" / diff_try_id / "state.json"
    ) or {}
    if isinstance(task_state.get("halt"), dict):
        halt_entry = task_state["halt"]
    elif isinstance(state.get("halt"), dict):
        halt_entry = state["halt"]

    diff = None
    if ended:
        diff = _read_diff(
            project_root,
            diff_try_id,
            diff_branch,
            halt_entry,
            max_diff_lines,
        )

    return Outcome(
        ended=ended,
        headline=headline,
        tries=tries,
        merged=merged,
        merged_into=merged_into,
        diff=diff,
        next_command=next_command,
        reason=reason,
    )


# Short aliases used by the start command and screens.
start = start_first_task
progress = first_run_progress
read_progress = first_run_progress
outcome = first_run_outcome
read_outcome = first_run_outcome
