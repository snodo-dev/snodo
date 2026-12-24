"""Local-only shadow log for comparing Jev and scorer model selections.

This file is deliberately separate from the audit log and is never synced.
"""

from __future__ import annotations

import fcntl
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

DEFAULT_PATH = Path(".snodo/model_selection_shadow.jsonl")
_AGREEMENTS = ("agree", "disagree", "abstain", "no_jev")
_FIELDS = (
    "ts", "activity", "subject_id", "objective", "candidates", "jev_pick",
    "jev_probability", "jev_decided_by", "scorer_pick", "scorer_abstained",
    "scorer_reason", "agreement",
)


def _agreement(record: dict[str, Any]) -> str:
    if record["jev_decided_by"] == "default":
        return "no_jev"
    if record["scorer_abstained"]:
        return "abstain"
    pick = record.get("jev_argmax", record["jev_pick"])
    return "agree" if pick == record["scorer_pick"] else "disagree"


def append_record(
    record: dict[str, Any], path: str | Path = DEFAULT_PATH
) -> bool:
    """Append a validated decision record; return False for any write failure."""
    try:
        row = {key: record[key] for key in _FIELDS if key != "agreement"}
        sampled = record.get("sampled")
        temperature = record.get("temperature")
        jev_argmax = record.get("jev_argmax")
        agreement_row = row
        if isinstance(jev_argmax, str):
            agreement_row = {**row, "jev_argmax": jev_argmax}
        row["agreement"] = _agreement(agreement_row)
        probabilities = record.get("jev_probabilities")
        if (
            isinstance(probabilities, dict)
            and all(
                isinstance(candidate, str)
                and isinstance(probability, (int, float))
                and not isinstance(probability, bool)
                for candidate, probability in probabilities.items()
            )
        ):
            row["jev_probabilities"] = probabilities
        confidence = record.get("jev_confidence")
        if isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
            row["jev_confidence"] = confidence
        task_text_length = record.get("task_text_length")
        if isinstance(task_text_length, int) and not isinstance(task_text_length, bool) and task_text_length >= 0:
            row["task_text_length"] = task_text_length
        if isinstance(sampled, bool):
            row["sampled"] = sampled
        if isinstance(temperature, (int, float)) and not isinstance(temperature, bool):
            row["temperature"] = temperature
        if isinstance(jev_argmax, str):
            row["jev_argmax"] = jev_argmax
        if row["jev_decided_by"] not in ("jev", "default"):
            return False
        if not isinstance(row["scorer_abstained"], bool):
            return False
        if not isinstance(row["candidates"], list):
            return False
        if row["jev_probability"] is not None and not isinstance(row["jev_probability"], (int, float)):
            return False
        # Only the explicit decision schema is persisted; arbitrary task/query fields are discarded.
        encoded = (json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("ab") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            handle.write(encoded)
            handle.flush()
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return True
    except Exception:
        return False


def read_records(path: str | Path = DEFAULT_PATH) -> list[dict[str, Any]]:
    """Read valid JSON object lines, skipping malformed or unreadable data."""
    rows = []
    try:
        with Path(path).open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                    if isinstance(row, dict):
                        rows.append(row)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
    except OSError:
        pass
    return rows


def summarize(activity: str, records: Iterable[dict[str, Any]] | None = None,
              path: str | Path = DEFAULT_PATH) -> dict[str, Any]:
    """Summarize agreement and model selections for one activity."""
    selected = [r for r in (records if records is not None else read_records(path))
                if r.get("activity") == activity]
    agreements = Counter(r.get("agreement") for r in selected)
    counts = {key: agreements.get(key, 0) for key in _AGREEMENTS}
    comparisons = counts["agree"] + counts["disagree"]
    jev = Counter(r["jev_pick"] for r in selected
                  if r.get("jev_decided_by") == "jev" and r.get("jev_pick") is not None)
    scorer = Counter(r["scorer_pick"] for r in selected
                     if r.get("scorer_pick") is not None)
    top_probabilities = []
    size_buckets: dict[str, dict[str, Any]] = {}
    for row in selected:
        probabilities = row.get("jev_probabilities")
        top_probability = (
            max(probabilities.values())
            if isinstance(probabilities, dict) and probabilities
            and all(isinstance(value, (int, float)) and not isinstance(value, bool)
                    for value in probabilities.values())
            else row.get("jev_probability")
        )
        if isinstance(top_probability, (int, float)) and not isinstance(top_probability, bool):
            top_probabilities.append(float(top_probability))
        length = row.get("task_text_length")
        winner = row.get("jev_pick")
        if isinstance(length, int) and not isinstance(length, bool) and length >= 0 and winner is not None:
            bucket = _task_size_bucket(length)
            aggregate = size_buckets.setdefault(bucket, {"decisions": 0, "winners": {}, "mean_top_probability": None, "_probabilities": []})
            aggregate["decisions"] += 1
            aggregate["winners"][winner] = aggregate["winners"].get(winner, 0) + 1
            if isinstance(top_probability, (int, float)) and not isinstance(top_probability, bool):
                aggregate["_probabilities"].append(float(top_probability))
    for aggregate in size_buckets.values():
        values = aggregate.pop("_probabilities")
        aggregate["mean_top_probability"] = sum(values) / len(values) if values else None
    abstain_reasons = Counter(
        r.get("scorer_reason") or "unspecified"
        for r in selected
        if r.get("scorer_abstained") is True
    )
    return {
        "activity": activity,
        "total_decisions": len(selected),
        "sampled_decisions": sum(1 for r in selected if r.get("sampled") is True),
        "abstain_reasons": dict(abstain_reasons),
        "agreement_counts": counts,
        "agreement_rate": counts["agree"] / comparisons if comparisons else None,
        "jev_picks": dict(jev),
        "scorer_picks": dict(scorer),
        "candidate_wins": dict(jev),
        "mean_top_probability": sum(top_probabilities) / len(top_probabilities) if top_probabilities else None,
        "task_size_buckets": size_buckets,
    }


def _task_size_bucket(length: int) -> str:
    """Return a stable, human-readable bucket for task text size."""
    if length < 500:
        return "0-499"
    if length < 1000:
        return "500-999"
    if length < 2000:
        return "1000-1999"
    return "2000+"
