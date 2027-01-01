"""Rank a bounded shortlist of decision records for a task spec."""

import logging
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

from snodo.coders.read_memory import _canonical_rel_path, _normalize_path_arg

_logger = logging.getLogger(__name__)

_MAX_RECORDS = 1_000
_MAX_RECORD_SIZE = 10_000
_MAX_RESULTS = 8
_MAX_TOP_EXCERPT_CHARS = 1_200
_MAX_EXCERPT_CHARS = 500
_MAX_TOTAL_CHARS = 8_000
_MAX_TITLE_RECORDS = 300
MAX_OPENED_RECORDS = 16
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_DECISION_RE = re.compile(r"^#{1,6}\s+Decision\s*$", re.IGNORECASE | re.MULTILINE)
_HEADING_RE = re.compile(r"^#{1,6}\s+", re.MULTILINE)
_TITLE_RE = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$", re.MULTILINE)
_STATUS_HEADING_RE = re.compile(r"^##\s+Status\s*\n+([^\n]+)", re.IGNORECASE | re.MULTILINE)
_STATUS_LINE_RES = (
    re.compile(r"^\s*(?:[-*]\s*)?\*\*Status:?\*\*:?\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"^\s*(?:[-*]\s*)?Status:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE),
)


def _record_paths(workspace: Any, directory: str, limit: Optional[int] = _MAX_RECORDS) -> List[str]:
    found: List[str] = []
    pending = [directory]
    while pending and (limit is None or len(found) < limit):
        current = pending.pop()
        for name in sorted(workspace.list_files(current), reverse=True):
            path = f"{current.rstrip('/')}/{name}" if current != "." else name
            if name.startswith(".") or name.lower() == "readme.md":
                continue
            if name.lower().endswith(".md"):
                found.append(path)
                if limit is not None and len(found) >= limit:
                    break
            else:
                try:
                    if workspace.list_files(path):
                        pending.append(path)
                except Exception:
                    continue
    return sorted(found)


def _sections(text: str):
    title_match = _TITLE_RE.search(text)
    title = title_match.group(1).strip() if title_match else ""
    status_match = _STATUS_HEADING_RE.search(text)
    status = status_match.group(1).strip() if status_match else ""
    if not status:
        for pattern in _STATUS_LINE_RES:
            match = pattern.search(text)
            if match:
                status = match.group(1).strip()
                break
    decision_match = _DECISION_RE.search(text)
    excerpt = ""
    if decision_match:
        start = decision_match.end()
        next_heading = _HEADING_RE.search(text, start)
        excerpt = text[start:next_heading.start() if next_heading else len(text)].strip()
    return title, status, excerpt


def decision_record_titles(workspace: Any, directory: str) -> List[Dict[str, str]]:
    """Return path, title and status for every decision record in *directory*."""
    records: List[Dict[str, str]] = []
    for path in _record_paths(workspace, directory, limit=None):
        text = workspace.read_file(path)[:_MAX_RECORD_SIZE]
        title, status, _ = _sections(text)
        records.append({"path": path, "title": title, "status": status})
    return records


def _render_section(
    shortlist: List[Dict[str, str]], others: List[Dict[str, str]],
    total: int, missing: int,
) -> str:
    lines = [
        "\n## Suggested Decision Records\n",
        "Judge from the short list below and the titles of the other records. "
        "Open a record when its title concerns the ticket; leave the others closed.\n",
    ]
    for record in shortlist:
        lines.append(
            f"- {record.get('path', '')} — {record.get('title', '')} "
            f"(status: {record.get('status', '')})\n"
            f"  Decision: {record.get('excerpt', '')}\n"
        )
    if missing:
        lines.append(
            f"\n### Other Decision Records ({len(others)} of {total} shown; "
            f"{missing} missing — use list_files or summarize_directory to see them)\n"
        )
    else:
        lines.append("\n### Other Decision Records (complete)\n")
    for record in others:
        lines.append(
            f"- {record.get('path', '')} — {record.get('title', '')} "
            f"(status: {record.get('status', '')})\n"
        )
    return "".join(lines)


def decision_records_section(
    spec_text: str, workspace: Any, directory: str, limit: int,
) -> tuple[str, List[Dict[str, str]], List[Dict[str, str]]]:
    """Return (prompt section, shortlist, all record titles) for a judge."""
    shortlist = rank_decision_records(spec_text, workspace, directory)[:limit]
    if not shortlist:
        return "", [], []
    records = decision_record_titles(workspace, directory)
    shortlisted = {item.get("path", "") for item in shortlist}
    other_records = [item for item in records if item["path"] not in shortlisted]
    room = max(0, _MAX_TITLE_RECORDS - len(shortlist))
    listed = other_records[:room]
    missing = len(other_records) - len(listed)
    total = len(shortlist) + len(other_records)
    return _render_section(shortlist, listed, total, missing), shortlist, records


def rank_decision_records(spec_text: str, workspace: Any, directory: str) -> List[Dict[str, str]]:
    """Return up to eight records ranked against *spec_text*, or [] on failure.

    The workspace is accessed only through its read/list methods. The FTS index
    is temporary and in-memory; failures intentionally leave the caller's
    existing full-tree behavior available.
    """
    try:
        query_terms = list(dict.fromkeys(_TOKEN_RE.findall(spec_text or "")))
        if not query_terms:
            return []
        query = " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in query_terms)
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE VIRTUAL TABLE records USING fts5(path, title, status, decision)")
        rows = []
        for path in _record_paths(workspace, directory):
            if len(rows) >= _MAX_RECORDS:
                break
            text = workspace.read_file(path)[:_MAX_RECORD_SIZE]
            title, status, decision = _sections(text)
            rows.append((path, title, status, decision, text))
        for path, title, status, excerpt, text in rows:
            connection.execute("INSERT INTO records VALUES (?, ?, ?, ?)", (path, title, status, text))
        ranked = connection.execute(
            "SELECT path, title, status, decision, bm25(records) AS score "
            "FROM records WHERE records MATCH ? ORDER BY score, path LIMIT ?",
            (query, _MAX_RESULTS),
        ).fetchall()
        result: List[Dict[str, str]] = []
        total = 0
        for rank, (path, title, status, _indexed, _score) in enumerate(ranked):
            row = next((entry for entry in rows if entry[0] == path), None)
            excerpt_limit = _MAX_TOP_EXCERPT_CHARS if rank < 3 else _MAX_EXCERPT_CHARS
            excerpt = row[3][:excerpt_limit] if row else ""
            item = {"path": path, "title": title, "status": status, "excerpt": excerpt}
            size = sum(len(value) for value in item.values())
            if total + size > _MAX_TOTAL_CHARS:
                break
            result.append(item)
            total += size
        connection.close()
        return result
    except Exception:
        return []


class OpenedRecordBound:
    """Bound how many different decision records a shortlist check opens."""

    def __init__(
        self, directory: str, project_root: Any = None, *,
        excluded: Any = (), rules_mode: bool = False,
    ) -> None:
        try:
            self._root = Path(str(project_root)).resolve() if project_root else None
        except Exception:
            self._root = None
        self._directory = _canonical_rel_path(directory, self._root).rstrip("/") or "."
        self._opened: set[str] = set()
        self._refused = 0
        self._excluded: set[str] = set()
        for item in excluded or ():
            try:
                self._excluded.add(_canonical_rel_path(item, self._root))
            except Exception:
                continue
        self._rules_mode = bool(rules_mode)

    def _record_path(self, tool_name: str, args: Any) -> Optional[str]:
        if tool_name not in ("read_file", "read_file_lines") or not isinstance(args, dict):
            return None
        path = _normalize_path_arg(args, self._root)
        if not path or not path.lower().endswith(".md"):
            return None
        name = path.rsplit("/", 1)[-1]
        if name.startswith(".") or name.lower() == "readme.md":
            return None
        if self._directory != "." and not path.startswith(self._directory + "/"):
            return None
        if path in self._excluded:
            return None
        return path

    def deny(self, tool_name: str, args: Any, turn: int, examination: List[str]) -> Optional[str]:
        path = self._record_path(tool_name, args)
        if path is None or path in self._opened or len(self._opened) < MAX_OPENED_RECORDS:
            return None
        self._refused += 1
        examination.append(
            f"turn {turn}: {tool_name} {path} (not opened — {self._refused} decision "
            f"record(s) asked for and not opened; bound {MAX_OPENED_RECORDS})"
        )
        reference = (
            "The decision rules and the records given are above."
            if self._rules_mode
            else "The short list and the titles are above."
        )
        return (
            f"Not opened: '{path}' — this check has already opened "
            f"{MAX_OPENED_RECORDS} different decision records in '{self._directory}'. "
            f"{reference} Deliver your verdict now by "
            "calling submit_verdict; if a record that was not opened seems to decide "
            "the question, name it in the verdict."
        )

    def record_opened(self, tool_name: str, args: Any, result: Any = None) -> None:
        if isinstance(result, BaseException):
            return
        path = self._record_path(tool_name, args)
        if path is not None:
            self._opened.add(path)

    def finish_examination(self, examination: List[str]) -> None:
        if self._refused:
            examination.append(
                f"{self._refused} decision record(s) asked for and not opened"
            )

def _project_root(workspace: Any, context: Any) -> Path:
    root = getattr(workspace, "project_root", None) if workspace is not None else None
    if not isinstance(root, (str, Path)):
        root = getattr(context, "working_directory", None)
    if not isinstance(root, (str, Path)) or not str(root):
        root = "."
    try:
        return Path(str(root)).resolve()
    except Exception:
        return Path(".").resolve()


def read_record_text(workspace: Any, root: Path, source: str) -> str:
    if workspace is not None:
        try:
            text = workspace.read_file(source)
            if isinstance(text, str):
                return text
            if isinstance(text, (bytes, bytearray)):
                return bytes(text).decode("utf-8", errors="replace")
        except Exception as exc:
            _logger.debug("Workspace record read failed for %s: %s", source, exc)
    path = Path(str(source))
    if not path.is_absolute():
        path = Path(root) / path
    return path.read_bytes().decode("utf-8")


def _rule_names(rule_set: Any) -> List[str]:
    names: List[str] = []
    for record in rule_set.records:
        for index in range(1, len(record.rules) + 1):
            names.append(f"{record.adr}.{index}")
    return names


def _rules_file_note(root: Path, rules_path: str, rule_set: Any) -> Optional[str]:
    from snodo.validators.decision_rules import render_yaml

    normalized = rules_path.replace("\\", "/")
    path = Path(root) / normalized
    try:
        actual = path.read_text(encoding="utf-8")
    except OSError:
        return (
            f"decision rules file {rules_path} is missing; "
            "run 'snodo adr rules' to create it."
        )
    if actual != render_yaml(rule_set):
        return (
            f"decision rules file {rules_path} is out of date: it differs from "
            "the records; run 'snodo adr rules' to update it."
        )
    return None


def _prepare_decision_rules(
    context: Any, workspace: Any, ask: Any, progress: Any, label: str,
    rules_path: str,
) -> Dict[str, Any]:
    from snodo.validators import decision_rules as rules_module
    from snodo.validators import decision_steps

    result: Dict[str, Any] = {
        "section": "", "examined": [], "read_set_entries": [], "opened": None,
    }
    root = _project_root(workspace, context)
    normalized = rules_path.replace("\\", "/")
    folder = normalized.rsplit("/", 1)[0] if "/" in normalized else "."
    folder = folder or "."
    try:
        rule_set = rules_module.collect_rules(folder, root)
    except Exception:
        _logger.debug("Decision rules collection failed", exc_info=True)
        rule_set = rules_module.RuleSet(records=[], missing=[])
    try:
        note = _rules_file_note(root, rules_path, rule_set)
    except Exception:
        note = None
    if note and progress is not None:
        progress(f"    {label}: {note}")
    touched: List[Dict[str, str]] = []
    try:
        answer = ask(decision_steps.touched_rules_prompt(rule_set, context.task.spec))
        touched = decision_steps.read_touched_rules(answer, rule_set)
    except Exception:
        _logger.debug(
            "Decision touched-rules question failed; continuing with rules alone",
            exc_info=True,
        )

    def reader(source: str) -> str:
        return read_record_text(workspace, root, source)

    try:
        records = decision_steps.records_for(touched, rule_set, reader)
    except Exception:
        _logger.debug("Decision record loading failed", exc_info=True)
        records = []
    try:
        result["section"] = decision_steps.decision_section(
            rule_set, touched, records
        )
    except Exception:
        _logger.debug("Decision section building failed", exc_info=True)
    names = _rule_names(rule_set)
    result["examined"].append(
        "prompt: decision rules " + (", ".join(names) if names else "(none)")
    )
    result["examined"].extend(
        f"prompt: preloaded decision record {item['source']}" for item in records
    )
    try:
        result["opened"] = OpenedRecordBound(
            folder, root,
            excluded=[item["source"] for item in records],
            rules_mode=True,
        )
    except Exception:
        _logger.debug("Decision record bound setup failed", exc_info=True)
    if workspace is not None:
        try:
            from snodo.validators import read_set as read_set_module

            result["read_set_entries"] = [
                read_set_module.build_decision_rules_entry(
                    folder, normalized, rule_set, touched, records, reader,
                )
            ]
        except Exception:
            _logger.debug("Decision rules read-set entry failed", exc_info=True)
            result["read_set_entries"] = [None]
    return result


def _prepare_shortlist(
    context: Any, workspace: Any, directory: str, limit: int,
) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "section": "", "examined": [], "read_set_entries": [], "opened": None,
    }
    try:
        section, shortlist, records = decision_records_section(
            context.task.spec, workspace, directory, limit
        )
    except Exception:
        _logger.debug("Decision shortlist ranking failed", exc_info=True)
        return result
    result["section"] = section
    result["examined"] = [
        f"prompt: preloaded decision record {item['path']}" for item in shortlist
    ]
    try:
        result["opened"] = (
            OpenedRecordBound(directory, getattr(workspace, "project_root", None))
            if shortlist else None
        )
    except Exception:
        _logger.debug("Decision record bound setup failed", exc_info=True)
    if shortlist:
        try:
            from snodo.validators import read_set as read_set_module

            result["read_set_entries"] = [
                read_set_module.build_shortlist_entry(
                    directory, limit, shortlist, records
                )
            ]
        except Exception:
            _logger.debug(
                "Decision shortlist read-set entry failed", exc_info=True
            )
            result["read_set_entries"] = [None]
    return result


def prepare_decision_context(
    context: Any, workspace: Any, ask: Any,
    progress: Any = None, label: str = "",
) -> Dict[str, Any]:
    """Prepare decision prompt text, examined entries, reuse basis and bound."""
    directory = getattr(context, "decision_shortlist_path", None)
    limit = getattr(context, "decision_shortlist_limit", None)
    protocol = getattr(context, "protocol", None)
    rules_path = getattr(protocol, "decision_rules", None)
    phase = getattr(context, "phase", "")
    if directory and phase in ("", "pre_execute") and isinstance(rules_path, str) and rules_path:
        return _prepare_decision_rules(
            context, workspace, ask, progress, label, rules_path
        )
    if directory and limit and workspace is not None:
        return _prepare_shortlist(context, workspace, directory, limit)
    return {"section": "", "examined": [], "read_set_entries": [], "opened": None}
