"""Look back at the reviews of a repository.

FILE: snodo/review/history.py

The records are written by ``snodo.infrastructure.review_runs`` into the snodo
home.  This module reads them for a person: a short summary, a Markdown export,
and two ways to tidy up.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from snodo.infrastructure import review_runs


def _seconds(record: dict[str, Any]) -> float:
    """How long a review took, or has taken so far when it still runs."""
    started = datetime.fromisoformat(record["started_at"])
    ended = record.get("ended_at")
    finished = datetime.fromisoformat(ended) if ended else datetime.now()
    return max(0.0, (finished - started).total_seconds())


def _tokens(record: dict[str, Any]) -> int:
    return sum(
        int(model.get("input_tokens", 0)) + int(model.get("output_tokens", 0))
        for model in record["models"]
    )


def summarize(project_root: str | Path) -> dict[str, Any]:
    """Count the reviews of a repository with their average time and tokens."""
    records = review_runs.list_review_runs(project_root)
    if not records:
        return {"reviews": 0, "average_seconds": 0.0, "average_tokens": 0}
    return {
        "reviews": len(records),
        "average_seconds": sum(_seconds(record) for record in records) / len(records),
        "average_tokens": sum(_tokens(record) for record in records) // len(records),
    }


def forget_review(review_id: str) -> bool:
    """Delete one review record by its id."""
    path = review_runs.reviews_dir() / f"{review_id}.json"
    if not path.exists():
        return False
    path.unlink()
    return True


def forget_old_reviews(project_root: str | Path, *, keep: int = 20) -> int:
    """Keep the newest *keep* records, delete the rest and say how many went."""
    records = review_runs.list_review_runs(project_root)
    surplus = records[: max(0, len(records) - keep)]
    removed = 0
    for record in surplus:
        try:
            forget_review(record["id"])
        except OSError:
            pass
        removed += 1
    return removed


def export_markdown(project_root: str | Path, target: str | Path) -> Path:
    """Write the review history as a Markdown table that only the owner can read."""
    lines = [
        "| Review | Change | Title | Status | Findings | Tokens |",
        "|---|---|---|---|---:|---:|",
    ]
    for record in review_runs.list_review_runs(project_root):
        number = record.get("pull_request")
        change = f"#{number}" if number else f"{record.get('base', '?')}..{record.get('head', '?')}"
        title = str(record.get("title", "")).replace("|", "\\|")
        lines.append(
            f"| {record['id']} | {change} | {title} | {record['status']} "
            f"| {record.get('findings', 0)} | {_tokens(record)} |"
        )
    path = Path(target)
    temporary = path.with_name(f".{path.name}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    os.replace(temporary, path)
    return path
