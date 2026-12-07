"""Rank a bounded shortlist of decision records for a task spec."""

import re
import sqlite3
from typing import Any, Dict, List

_MAX_RECORDS = 200
_MAX_RECORD_CHARS = 100_000
_MAX_RECORD_SIZE = 10_000
_MAX_RESULTS = 8
_MAX_TOP_EXCERPT_CHARS = 1_200
_MAX_EXCERPT_CHARS = 500
_MAX_TOTAL_CHARS = 8_000
_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")
_DECISION_RE = re.compile(r"^#{1,6}\s+Decision\s*$", re.IGNORECASE | re.MULTILINE)
_HEADING_RE = re.compile(r"^#{1,6}\s+", re.MULTILINE)


def _record_paths(workspace: Any, directory: str) -> List[str]:
    found: List[str] = []
    pending = [directory]
    while pending and len(found) < _MAX_RECORDS:
        current = pending.pop()
        for name in sorted(workspace.list_files(current), reverse=True):
            path = f"{current.rstrip('/')}/{name}" if current != "." else name
            if name.startswith("."):
                continue
            if name.lower().endswith(".md"):
                found.append(path)
                if len(found) >= _MAX_RECORDS:
                    break
            else:
                try:
                    if workspace.list_files(path):
                        pending.append(path)
                except Exception:
                    continue
    return sorted(found)


def _sections(text: str):
    title_match = _HEADING_RE.search(text)
    title = title_match.group(0).lstrip("# ").strip() if title_match else ""
    status_match = re.search(r"^##\s+Status\s*\n+([^\n]+)", text, re.IGNORECASE | re.MULTILINE)
    status = status_match.group(1).strip() if status_match else ""
    decision_match = _DECISION_RE.search(text)
    excerpt = ""
    if decision_match:
        start = decision_match.end()
        next_heading = _HEADING_RE.search(text, start)
        excerpt = text[start:next_heading.start() if next_heading else len(text)].strip()
    return title, status, excerpt


def rank_decision_records(spec_text: str, workspace: Any, directory: str) -> List[Dict[str, str]]:
    """Return up to eight records ranked against *spec_text*, or [] on failure.

    The workspace is accessed only through its read/list methods. The FTS index
    is temporary and in-memory; failures intentionally leave the caller's
    existing full-tree behavior available.
    """
    try:
        query_terms = _TOKEN_RE.findall(spec_text or "")
        if not query_terms:
            return []
        query = " OR ".join(f'"{term.replace(chr(34), chr(34) * 2)}"' for term in query_terms[:100])
        connection = sqlite3.connect(":memory:")
        connection.execute("CREATE VIRTUAL TABLE records USING fts5(path, title, status, decision)")
        rows = []
        consumed = 0
        for path in _record_paths(workspace, directory):
            if len(rows) >= _MAX_RECORDS or consumed >= _MAX_RECORD_CHARS:
                break
            text = workspace.read_file(path)[:_MAX_RECORD_SIZE]
            remaining = _MAX_RECORD_CHARS - consumed
            text = text[:remaining]
            consumed += len(text)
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
