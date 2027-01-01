"""Content-addressed cache for validator verdicts (Fixes #246).

FILE: snodo/validators/verdict_cache.py

A verdict is a function of the question the judge was asked.  When every
input the judge actually looked at is unchanged, the answer it already gave
stands, and re-buying that answer is pure waste — validators are the majority
of the LLM calls a task makes.  This module stores a verdict under a digest
of those inputs and returns it on the next identical question.

The key covers, for every cached verdict:

- the validator's id and type,
- the exact text of its criteria (an edited criterion is a new question),
- the declared tools (a judge that may read the tree was asked more),
- the model that answered,
- the protocol id and version,
- the current mode,
- the evaluation phase,
- the subject (see ``snodo.validators.runner`` — the spec for a proposal judge,
  the commit/tree for a tool-using post-execute judge, and both composed for
  other tool-using pre-execute judges; a replayable-workspace pre-execute judge
  uses the spec alone),
- the token and tool-turn budgets.

For replayable-workspace pre-execute judges, a stored record may also include
an optional ``read_set`` of file and listing observations and the decision
shortlist. The runner replays it and reuses the verdict only when every
observation matches; see ADR 021 for the rule.

The cache lives with the project's own state (``.snodo/verdict_cache.json``),
never in the operator's home, so it cannot cross projects.  It is an
optimisation only: a cold, deleted, corrupt or unwritable cache degrades to a
fresh judgement and a debug line — never a halt, never a governance change.
The audit log never holds cache entries; a reused verdict reaches the audit
trail through the result it is, flagged ``reused``. Its provenance names the
original question and gathering time using identifiers and digests only.

Writes are batched: the whole-file atomic replace is kept, but a run rewrites
the file only on its first store, every ``FLUSH_BATCH_SIZE`` new verdicts,
after ``FLUSH_INTERVAL_SECONDS``, when explicitly flushed/closed, and on normal
process exit.  A process also remembers the parsed content of each cache file
it has read, keyed by path, mtime and size, so launching another task in the
same process reuses those entries without re-reading or re-parsing the file.
"""

from __future__ import annotations

import atexit
import copy
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
import weakref
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

#: Name of the cache file inside the project's ``.snodo/`` directory.
CACHE_FILENAME = "verdict_cache.json"

#: Bumped whenever the on-disk shape changes; a mismatch discards the old
#: file rather than guessing at it.
SCHEMA_VERSION = 2

#: Upper bound on stored verdicts.  The cache is bounded so a long-lived
#: project cannot grow it without limit; least-recently-used entries are
#: dropped first.
DEFAULT_MAX_ENTRIES = 2000

#: Rewrite the whole cache file after at most this many new verdicts.
FLUSH_BATCH_SIZE = 32

#: Rewrite the whole cache file after at most this many seconds of dirty use.
FLUSH_INTERVAL_SECONDS = 1.0


class _ParsedFile:
    """The parsed payload of one cache file, tied to its stat signature."""

    __slots__ = ("mtime_ns", "size", "payload")

    def __init__(self, mtime_ns: int, size: int, payload: Any) -> None:
        self.mtime_ns = mtime_ns
        self.size = size
        self.payload = payload


_PARSED_CACHE_LOCK = threading.Lock()
_PARSED_CACHE: Dict[str, _ParsedFile] = {}

_LIVE_CACHES: "weakref.WeakSet[VerdictCache]" = weakref.WeakSet()


def _parsed_cache_key(path: Path) -> str:
    try:
        return os.path.abspath(os.fspath(path))
    except Exception:  # noqa: BLE001 — path quirks must not break the cache
        return str(path)


def _cached_parsed_payload(path: Path, st: os.stat_result) -> Any:
    """Return this process's parsed payload when *path*'s stat is unchanged."""
    key = _parsed_cache_key(path)
    with _PARSED_CACHE_LOCK:
        snapshot = _PARSED_CACHE.get(key)
        if (
            snapshot is not None
            and snapshot.mtime_ns == st.st_mtime_ns
            and snapshot.size == st.st_size
        ):
            return snapshot.payload
    return None


def _remember_parsed_payload(path: Path, st: os.stat_result, payload: Any) -> None:
    key = _parsed_cache_key(path)
    with _PARSED_CACHE_LOCK:
        _PARSED_CACHE[key] = _ParsedFile(st.st_mtime_ns, st.st_size, payload)


def _forget_parsed_payload(path: Path) -> None:
    key = _parsed_cache_key(path)
    with _PARSED_CACHE_LOCK:
        _PARSED_CACHE.pop(key, None)


def _flush_live_caches() -> None:
    """Best-effort flush of every cache still alive at process exit."""
    for cache in list(_LIVE_CACHES):
        try:
            cache.flush()
        except BaseException:  # noqa: BLE001 — exit must not be disturbed
            continue


atexit.register(_flush_live_caches)


def question_key(question: Dict[str, Any]) -> str:
    """Digest a question's safe, canonical identity, also stored alongside it."""
    canonical = json.dumps(
        question, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def spec_subject(context: Any, v: Any = None) -> str:
    """Digest the specification a judge reads.

    A wave-scoped judge sees every task specification in its wave.  Sort the
    collection before hashing so the subject does not depend on which sibling
    task happened to dispatch the judge first.
    """
    spec = getattr(getattr(context, "task", None), "spec", "") or ""
    tooling = getattr(v, "tooling", None) or {}
    wave_specs = getattr(context, "wave_specs", None)
    if wave_specs is None:
        wave_specs = (getattr(context, "metadata", None) or {}).get("wave_specs")
    if tooling.get("scope") == "wave" and wave_specs:
        payload = json.dumps(
            sorted(str(item) for item in wave_specs),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        spec = payload
    return "spec:" + hashlib.sha256(spec.encode("utf-8")).hexdigest()


def tree_subject(context: Any) -> Optional[str]:
    """Digest the repository state a tool-using judge reads.

    HEAD names the commit under judgement; the diff anchor and the working
    diff/status are folded in so an uncommitted change is not silently
    treated as the commit that was judged.  Returns None when the state
    cannot be established — the caller must then not cache the verdict.
    """
    git = getattr(context, "git_mcp", None)
    if git is None:
        return None
    try:
        head = git.get_head_sha()
    except Exception as e:  # noqa: BLE001 — no tree identity, no cache
        logger.debug("Verdict cache: could not read HEAD for tree subject: %s", e)
        return None
    if not isinstance(head, str) or not head.strip():
        return None
    parts = [f"head:{head.strip()}"]
    base = getattr(context, "base_ref", None)
    if base:
        parts.append(f"base:{base}")
    for getter in ("read_diff", "get_status"):
        fn = getattr(git, getter, None)
        if fn is None:
            continue
        try:
            value = fn()
        except Exception as e:  # noqa: BLE001 — partial tree identity is no identity
            logger.debug(
                "Verdict cache: %s failed, tree subject unavailable: %s", getter, e
            )
            return None
        if not isinstance(value, str):
            return None
        parts.append(f"{getter}:{hashlib.sha256(value.encode('utf-8')).hexdigest()}")
    return "tree|" + "|".join(parts)


def compute_verdict_question(
    *,
    validator_id: str,
    validator_type: str,
    criteria: Any,
    tools: Any,
    model: str,
    protocol_id: str,
    protocol_version: str,
    mode_id: str,
    phase: str,
    subject: str,
    max_tokens: Any,
    max_tool_turns: Any,
    decision_shortlist_path: Any = None,
    decision_shortlist_limit: Any = None,
    decision_rules: Any = None,
    subject_kind: str = "",
    subject_id: str = "",
    reasoning_effort: Any = None,
) -> Dict[str, Any]:
    """Describe exactly the keyed question without persisting sensitive inputs.

    Criteria and subject contents are digested; readable identifiers describe
    whose question it was, while the digests let an operator compare inputs.
    Even a tree's base ref is hashed, not copied into the audit trail.
    """
    question = {
        "validator_id": validator_id,
        "validator_type": validator_type,
        "criteria_digest": question_key({"criteria": list(criteria or [])}),
        "tools": list(tools or []),
        "model": model or "",
        "protocol_id": protocol_id or "",
        "protocol_version": protocol_version or "",
        "mode_id": mode_id or "",
        "phase": phase or "",
        "subject": {
            "kind": subject_kind,
            "id": subject_id,
            "digest": hashlib.sha256(subject.encode("utf-8")).hexdigest(),
        },
        "max_tokens": max_tokens,
        "max_tool_turns": max_tool_turns,
    }
    if reasoning_effort is not None:
        question["reasoning_effort"] = reasoning_effort
    if decision_shortlist_path is not None or decision_shortlist_limit is not None:
        question["decision_shortlist_path"] = decision_shortlist_path
        question["decision_shortlist_limit"] = decision_shortlist_limit
    if isinstance(decision_rules, str) and decision_rules:
        question["decision_rules"] = decision_rules
    return question


def compute_verdict_key(**kwargs: Any) -> str:
    """Return the content digest of one validation question.

    Every field participates in the digest.  Omitting one would let two
    genuinely different questions collide, which is the dangerous direction;
    including one that is not actually load-bearing only costs a cache miss.
    """
    return question_key(compute_verdict_question(**kwargs))


def default_cache_path(project_root: str | Path) -> Path:
    """Return the cache path for *project_root* (``<root>/.snodo/...``)."""
    return Path(project_root) / ".snodo" / CACHE_FILENAME


def cache_for_project(project_root: str | Path) -> Optional["VerdictCache"]:
    """Build the project's verdict cache, or None when it cannot be built.

    The production entry point.  It never raises: a cache that cannot be
    opened degrades to fresh judgement and a debug line, never a halt.
    """
    try:
        return VerdictCache(
            default_cache_path(project_root), project_root=project_root
        )
    except Exception as e:  # noqa: BLE001 — an optimisation must not halt a run
        logger.debug("Verdict cache unavailable for %s: %s", project_root, e)
        return None


class VerdictCache:
    """A project-local, content-addressed store of validator verdicts.

    Thread-safe for the runner's bounded thread pool.  Never raises on read
    or write: any failure is logged at debug and treated as a miss, because
    the cache must not become a correctness dependency.
    """

    def __init__(
        self,
        path: str | Path,
        project_root: str | Path = "",
        max_entries: int = DEFAULT_MAX_ENTRIES,
    ) -> None:
        self.path = Path(path)
        self.project_root = str(project_root or "")
        self.max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._dirty = False
        self._pending_writes = 0
        self._has_flushed = False
        self._last_flush_at = time.monotonic()
        self._load()
        _LIVE_CACHES.add(self)

    # ------------------------------------------------------------------
    # Read / write
    # ------------------------------------------------------------------

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        """Return an isolated stored record for inspection, or None on a miss.

        Serving it as a verdict additionally requires the runner to match the
        recorded question against today's question and validate the result.
        """
        try:
            with self._lock:
                entry = self._entries.get(key)
                if entry is None:
                    return None
                entry["last_used"] = time.time()
                return copy.deepcopy(entry)
        except Exception as e:  # noqa: BLE001 — cache reads must never halt
            logger.debug("Verdict cache read failed: %s", e)
            return None

    def put(self, key: str, result: Any, *, question: Dict[str, Any]) -> None:
        """Store *result* under *key*, evicting and flushing as needed.

        Only a genuine verdict reaches here (the caller filters errors and
        skipped passes); this method also checks defensively at the boundary.
        An error and a skipped pass are never stored or reused.
        """
        try:
            if (getattr(result, "error", False) or getattr(result, "skipped", False)
                    or not getattr(result, "cacheable", True)
                    or getattr(result, "severity", None) not in ("pass", "warn", "blocker")
                    or question_key(question) != key
                    or question.get("validator_id") != result.validator_id):
                return
            now = time.time()
            record = {
                "validator_id": result.validator_id,
                "severity": result.severity,
                "justification": result.justification,
                "cited_criteria": list(getattr(result, "cited_criteria", None) or []),
                "tool_access_missing": copy.deepcopy(getattr(result, "tool_access_missing", None)),
                "question": copy.deepcopy(question),
                "stored_at": now,
                "last_used": now,
            }
            read_set = getattr(result, "read_set", None)
            if read_set is not None:
                record["read_set"] = copy.deepcopy(read_set)
            with self._lock:
                self._entries[key] = record
                self._evict_locked()
                self._dirty = True
                self._pending_writes += 1
                now_monotonic = time.monotonic()
                if (
                    not self._has_flushed
                    or self._pending_writes >= FLUSH_BATCH_SIZE
                    or now_monotonic - self._last_flush_at >= FLUSH_INTERVAL_SECONDS
                ):
                    self._flush_locked()
        except Exception as e:  # noqa: BLE001 — cache writes must never halt
            logger.debug("Verdict cache store failed: %s", e)

    def flush(self) -> None:
        """Persist any pending entries now; a failure is a debug line only."""
        try:
            with self._lock:
                if self._dirty:
                    self._flush_locked()
        except Exception as e:  # noqa: BLE001 — flush must never halt
            logger.debug("Verdict cache flush failed: %s", e)

    def close(self) -> None:
        """Flush pending entries; kept as an explicit end-of-run hook."""
        self.flush()

    def __enter__(self) -> "VerdictCache":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.flush()
        except BaseException:  # noqa: BLE001 — destructuring must not raise
            return

    def clear(self) -> None:
        """Drop every entry and delete the on-disk file."""
        with self._lock:
            self._entries = {}
            self._dirty = False
            self._pending_writes = 0
            self._has_flushed = False
            self._last_flush_at = time.monotonic()
            _forget_parsed_payload(self.path)
            try:
                self.path.unlink()
            except FileNotFoundError:
                return
            except OSError as e:  # noqa: BLE001 — clearing is best-effort
                logger.debug("Could not delete verdict cache %s: %s", self.path, e)

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _evict_locked(self) -> None:
        """Drop the least-recently-used entries down to ``max_entries``."""
        overflow = len(self._entries) - self.max_entries
        if overflow <= 0:
            return
        ordered = sorted(
            self._entries.items(),
            key=lambda kv: kv[1].get("last_used", 0),
        )
        for key, _ in ordered[:overflow]:
            self._entries.pop(key, None)

    def _load(self) -> None:
        """Load entries from disk; any problem starts from a clean slate.

        A file whose mtime and size match this process's cached parse is
        served from that parse without reading or decoding it again.
        """
        try:
            if not self.path.is_file():
                _forget_parsed_payload(self.path)
                return
            st = self.path.stat()
            payload = _cached_parsed_payload(self.path, st)
            if payload is None:
                raw = self.path.read_text(encoding="utf-8")
                payload = json.loads(raw)
                try:
                    st = self.path.stat()
                except OSError:
                    st = None
                if st is not None:
                    _remember_parsed_payload(self.path, st, payload)
            if not isinstance(payload, dict):
                return
            if payload.get("schema") != SCHEMA_VERSION:
                logger.debug(
                    "Verdict cache %s has schema %r, expected %d; ignoring",
                    self.path, payload.get("schema"), SCHEMA_VERSION,
                )
                return
            stored_project = payload.get("project") or ""
            if self.project_root and stored_project != self.project_root:
                logger.debug(
                    "Verdict cache %s belongs to project %s, not %s; ignoring",
                    self.path, stored_project, self.project_root,
                )
                return
            entries = payload.get("entries")
            if not isinstance(entries, dict):
                return
            cleaned: Dict[str, Dict[str, Any]] = {}
            for key, entry in entries.items():
                if isinstance(key, str) and isinstance(entry, dict):
                    cleaned[key] = copy.deepcopy(entry)
            self._entries = cleaned
            self._evict_locked()
        except Exception as e:  # noqa: BLE001 — corrupt cache is a miss
            _forget_parsed_payload(self.path)
            logger.debug(
                "Verdict cache %s could not be read (%s: %s); starting empty",
                self.path, type(e).__name__, e,
            )
            self._entries = {}

    def _flush_locked(self) -> bool:
        """Atomically persist entries; a write failure is a debug line only.

        The file is written whole and replaced atomically, so a reader never
        sees a partial write.  It is deliberately NOT a cross-process merge:
        two snodo runs in the same project each write the whole file, so
        concurrent runs can drop each other's entries.  That is acceptable
        for a best-effort optimisation — a dropped entry costs one fresh
        judgement, never correctness — and not a defect to "fix" with a lock
        the audit path would have to share.
        """
        if not self._dirty:
            return True
        self._pending_writes = 0
        self._last_flush_at = time.monotonic()
        self._has_flushed = True
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "schema": SCHEMA_VERSION,
                "project": self.project_root,
                "entries": self._entries,
            }
            fd, tmp_path = tempfile.mkstemp(
                dir=str(self.path.parent),
                prefix=".verdict_cache.",
                suffix=".tmp",
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, ensure_ascii=False, allow_nan=False)
                os.replace(tmp_path, self.path)
            except BaseException:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
        except Exception as e:  # noqa: BLE001 — cache writes must never halt
            logger.debug(
                "Verdict cache %s could not be written (%s: %s); continuing "
                "with fresh judgements",
                self.path, type(e).__name__, e,
            )
            return False
        self._dirty = False
        try:
            st = self.path.stat()
            snapshot = {
                "schema": SCHEMA_VERSION,
                "project": self.project_root,
                "entries": copy.deepcopy(self._entries),
            }
            _remember_parsed_payload(self.path, st, snapshot)
        except Exception as e:  # noqa: BLE001 — snapshot is an optimisation
            _forget_parsed_payload(self.path)
            logger.debug(
                "Verdict cache %s snapshot could not be updated: %s",
                self.path, e,
            )
        return True
