"""Summarize the saved demo run records into one markdown page."""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path
from typing import Any, Sequence

DEFAULT_RESULTS = Path(__file__).resolve().parents[1] / "demo" / "results"
EXPECTED_RUNS = (
    "bare-1",
    "bare-2",
    "bare-3",
    "governed-1",
    "governed-2",
    "governed-3",
)
_COLUMNS = (
    "Run",
    "Arm",
    "Outcome",
    "Halt type",
    "Wall seconds",
    "Tokens in",
    "Tokens out",
    "Cost (USD)",
    "Verification result",
)
_SPACE = re.compile(r"\s+")


def _scalar(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return str(value)
    if isinstance(value, str):
        return value
    return None


def _cell(value: Any) -> str:
    text = _scalar(value)
    if text is None:
        return "-"
    text = _SPACE.sub(" ", text).strip()
    if not text:
        return "-"
    text = text.replace("|", "\\|")
    if text[0] in "#-*+>":
        text = "\\" + text
    return text


def _number(field: str, value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return "-"
    if isinstance(value, float) and not math.isfinite(value):
        return "-"
    return str(value)


def _verification_status(record: dict[str, Any]) -> str:
    verification = record.get("verification")
    if not isinstance(verification, dict):
        return "-"
    return _cell(verification.get("status"))


def _load_record(run_dir: Path) -> dict[str, Any] | None:
    if not run_dir.is_dir():
        return None
    for path in sorted(run_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            return data
    return None


def summarize(results_dir: str | Path) -> str:
    """Build the markdown summary from the record folders under *results_dir*."""
    root = Path(results_dir)
    discovered = (
        {path.name for path in root.iterdir() if path.is_dir()}
        if root.is_dir()
        else set()
    )
    run_names = sorted(discovered | set(EXPECTED_RUNS))
    rows: list[tuple[str, dict[str, Any]]] = []
    missing: list[str] = []
    for name in run_names:
        record = _load_record(root / name)
        if record is None:
            missing.append(name)
        else:
            rows.append((name, record))

    lines = [
        "# Demo run summary",
        "",
        f"Records read: {len(rows)}.",
        "",
        "| " + " | ".join(_COLUMNS) + " |",
        "| " + " | ".join("---" for _ in _COLUMNS) + " |",
    ]
    for name, record in rows:
        cells = [
            _cell(name),
            _cell(record.get("arm")),
            _cell(record.get("outcome")),
            _cell(record.get("halt_type")),
            _number("wall_seconds", record.get("wall_seconds")),
            _number("input_tokens", record.get("input_tokens")),
            _number("output_tokens", record.get("output_tokens")),
            _number("cost_usd", record.get("cost_usd")),
            _verification_status(record),
        ]
        lines.append("| " + " | ".join(cells) + " |")

    lines.extend(["", "## Outcome counts by arm", ""])
    counts: dict[str, dict[str, int]] = {}
    for _, record in rows:
        arm = _cell(record.get("arm"))
        outcome = _cell(record.get("outcome"))
        by_outcome = counts.setdefault(arm, {})
        by_outcome[outcome] = by_outcome.get(outcome, 0) + 1
    if counts:
        for arm in sorted(counts):
            parts = [
                f"{outcome}: {counts[arm][outcome]}" for outcome in sorted(counts[arm])
            ]
            lines.append(f"- {arm}: {', '.join(parts)}")
    else:
        lines.append("- -")

    lines.extend(["", "## Notes", ""])
    lines.append("Values absent from a record show as '-'.")
    cost_missing = any(_scalar(record.get("cost_usd")) is None for _, record in rows)
    if rows and cost_missing:
        lines.append("Some records have no cost value; those cells show '-'.")
    elif not rows:
        lines.append("No records were read, so no cost values are shown.")
    lines.append(
        "The records do not say which machine served a run, so timings of "
        "different runs may come from different machines."
    )
    if missing:
        lines.append(f"Missing run folders: {', '.join(missing)}.")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--results",
        default=str(DEFAULT_RESULTS),
        help="Folder containing one subfolder per demo run",
    )
    args = parser.parse_args(argv)
    results_dir = Path(args.results)
    text = summarize(results_dir)
    output = results_dir / "summary.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")
    print(f"Wrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
