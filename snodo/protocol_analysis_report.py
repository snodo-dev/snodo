"""Build and render the read-only protocol analysis report.

The report joins the two per-cohort measurements that already exist:

* :func:`snodo.protocol_analysis.analyze_protocol_cohorts` supplies the cohort
  windows, validator verdicts, halt counts and first-pass measures.
* :func:`snodo.protocol_analysis_reviews.review_and_usage_by_cohort` supplies
  review outcomes and model usage for the same windows.

Both readers return plain data and already agree that a cohort is a time-based
period between saved protocol backups, not a protocol version. This module
only joins and formats that data. It writes nothing, never reads prompt or
completion text, and its renderers return strings instead of printing.

Rates and averages over an empty denominator stay ``None`` and render as a
dash. Validator percentages use fresh verdicts as their denominator.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from io import StringIO
from typing import Any

from rich import box
from rich.console import Console
from rich.table import Table

from snodo.cli.json_output import schema_name
from snodo.protocol_analysis import analyze_protocol_cohorts
from snodo.protocol_analysis_reviews import (
    USAGE_MEASURES,
    review_and_usage_by_cohort,
)


#: Schema identifier emitted by the JSON rendering, matching the
#: ``snodo.<command>.v<N>`` convention used by the task report.
SCHEMA = schema_name("protocol_analysis")

#: The time-based basis sentence shared with the underlying readers.
COHORT_BASIS_NOTE = (
    "Cohorts are time-based periods between saved protocol backups, "
    "not protocol versions."
)

#: Closing reading of the report: an association, not a causal claim.
ASSOCIATION_NOTE = (
    "Read these numbers as an association between a time-based period and its "
    "outcomes, not as proof that a protocol change caused them."
)


def _id_list_text(ids: list[Any], *, compact: bool, grouped: bool = False) -> str:
    if not compact:
        return ", ".join(str(item) for item in ids)
    if grouped:
        counts = Counter(str(item) for item in ids)
        items = [f"{item} ({count})" for item, count in counts.items()]
    else:
        items = [str(item) for item in ids]
    text = ", ".join(items[:5])
    if len(items) > 5:
        text += f", and {len(items) - 5} more"
    return text


def _missing_fragments(
    analysis: Mapping[str, Any], cohorts: list[dict[str, Any]], *, compact: bool = False
) -> list[str]:
    fragments: list[str] = []
    unassigned_ids = list(analysis.get("unassigned_ids") or [])
    if unassigned_ids:
        fragments.append(
            f"{len(unassigned_ids)} unassigned task(s): "
            + _id_list_text(unassigned_ids, compact=compact)
        )
    spanning_ids = list(analysis.get("spanning_ids") or [])
    if spanning_ids:
        fragments.append(
            f"{len(spanning_ids)} spanning task(s): "
            + _id_list_text(spanning_ids, compact=compact)
        )
    unmatched_ids = list(analysis.get("unmatched_review_ids") or [])
    if unmatched_ids:
        fragments.append(
            f"{len(unmatched_ids)} unmatched review(s): "
            + _id_list_text(unmatched_ids, compact=compact, grouped=True)
        )
    events_without_timestamp = int(analysis.get("events_without_timestamp") or 0)
    if events_without_timestamp:
        fragments.append(f"{events_without_timestamp} event(s) without a timestamp")
    ignored_backups = int(analysis.get("ignored_backup_count") or 0)
    if ignored_backups:
        fragments.append(f"{ignored_backups} ignored backup name(s)")

    first_pass_unknown = sum(
        int((cohort.get("first_pass") or {}).get("unknown_count") or 0)
        for cohort in cohorts
    )
    if first_pass_unknown:
        fragments.append(f"{first_pass_unknown} task(s) with unknown first-pass outcome")
    recovery_unknown = sum(
        int(cohort.get("recovery_unknown_count") or 0) for cohort in cohorts
    )
    if recovery_unknown:
        fragments.append(f"{recovery_unknown} task(s) with unknown recovery count")
    usage_missing = sum(
        int((cohort.get("usage") or {}).get("tasks_with_missing_values") or 0)
        for cohort in cohorts
    )
    if usage_missing:
        fragments.append(f"{usage_missing} task(s) with missing usage values")
    skipped_events = sum(int(cohort.get("skipped_events") or 0) for cohort in cohorts)
    if skipped_events:
        fragments.append(f"{skipped_events} skipped validator event(s)")
    return fragments


def _missing_payload(
    analysis: Mapping[str, Any], cohorts: list[dict[str, Any]]
) -> dict[str, Any]:
    return {
        "unassigned_count": int(analysis.get("unassigned_count") or 0),
        "unassigned_ids": list(analysis.get("unassigned_ids") or []),
        "spanning_count": int(analysis.get("spanning_count") or 0),
        "spanning_ids": list(analysis.get("spanning_ids") or []),
        "unmatched_review_count": int(analysis.get("unmatched_review_count") or 0),
        "unmatched_review_ids": list(analysis.get("unmatched_review_ids") or []),
        "events_without_timestamp": int(analysis.get("events_without_timestamp") or 0),
        "ignored_backup_count": int(analysis.get("ignored_backup_count") or 0),
        "first_pass_unknown_count": sum(
            int((cohort.get("first_pass") or {}).get("unknown_count") or 0)
            for cohort in cohorts
        ),
        "recovery_unknown_count": sum(
            int(cohort.get("recovery_unknown_count") or 0) for cohort in cohorts
        ),
        "usage_tasks_with_missing_values": sum(
            int((cohort.get("usage") or {}).get("tasks_with_missing_values") or 0)
            for cohort in cohorts
        ),
        "skipped_events": sum(
            int(cohort.get("skipped_events") or 0) for cohort in cohorts
        ),
    }


def build_protocol_analysis_report(project_root: str | Path) -> dict[str, Any]:
    """Build one plain-data analysis result for ``project_root``.

    The result carries the cohort windows, the validator, halt and first-pass
    measures, the review and usage measures, and a note listing what is
    missing or unmatched. Nothing is written and nothing is printed.
    """
    root = Path(project_root)
    measured = analyze_protocol_cohorts(root)
    review_read = review_and_usage_by_cohort(root, measured["cohorts"])

    review_windows = list(review_read.get("windows") or [])
    cohorts: list[dict[str, Any]] = []
    for index, base in enumerate(measured["cohorts"]):
        extra = review_windows[index] if index < len(review_windows) else {}
        cohort = dict(base)
        if "task_ids" in extra and not cohort.get("task_ids"):
            cohort["task_ids"] = list(extra["task_ids"])
        if "task_count" in extra and "task_count" not in cohort:
            cohort["task_count"] = extra["task_count"]
        review_outcomes = extra.get("review_outcomes")
        cohort["review_outcomes"] = (
            dict(review_outcomes)
            if isinstance(review_outcomes, Mapping)
            else {
                "accepted": 0,
                "amended": 0,
                "discarded": 0,
                "unreviewed": 0,
                "reviewed": 0,
                "total": 0,
                "acceptance_rate": None,
            }
        )
        usage = extra.get("usage")
        cohort["usage"] = (
            dict(usage)
            if isinstance(usage, Mapping)
            else {
                "tasks": {},
                "totals": {"calls": 0, **{measure: None for measure in USAGE_MEASURES}},
                "averages": {measure: None for measure in USAGE_MEASURES},
                "missing_counts": {measure: 0 for measure in USAGE_MEASURES},
                "tasks_with_missing_values": 0,
            }
        )
        cohorts.append(cohort)

    combined = {
        **measured,
        "unmatched_review_count": int(review_read.get("unmatched_review_count") or 0),
        "unmatched_review_ids": list(review_read.get("unmatched_review_ids") or []),
    }
    missing = _missing_payload(combined, cohorts)
    missing_note = "; ".join(_missing_fragments(combined, cohorts)) or "none"
    note = f"{COHORT_BASIS_NOTE} Missing or unmatched: {missing_note}."

    return {
        "schema": SCHEMA,
        "ok": True,
        "basis": measured.get("basis", "time-based periods, not protocol versions"),
        "cohort_basis": review_read.get("cohort_basis", "time-based"),
        "cohorts_are_time_based": True,
        "note": note,
        "missing_note": missing_note,
        "missing": missing,
        "cohort_count": len(cohorts),
        "cohorts": cohorts,
        "windows": cohorts,
        "unassigned_ids": list(measured.get("unassigned_ids") or []),
        "unassigned_count": int(measured.get("unassigned_count") or 0),
        "spanning_ids": list(measured.get("spanning_ids") or []),
        "spanning_count": int(measured.get("spanning_count") or 0),
        "ignored_backup_count": int(measured.get("ignored_backup_count") or 0),
        "events_without_timestamp": int(measured.get("events_without_timestamp") or 0),
        "unmatched_review_count": int(review_read.get("unmatched_review_count") or 0),
        "unmatched_review_ids": list(review_read.get("unmatched_review_ids") or []),
    }


def _value_text(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        text = f"{value:.4f}".rstrip("0").rstrip(".")
        return text or "0"
    return str(value)


def _percent_text(rate: Any) -> str:
    if rate is None:
        return "-"
    if isinstance(rate, (int, float)) and not isinstance(rate, bool):
        return f"{rate * 100:.1f}%"
    return str(rate)


def _rate_text(rate: Any, numerator: Any, denominator: Any) -> str:
    """Render a rate with its numerator and denominator beside it."""
    return (
        f"{_percent_text(rate)} "
        f"({_value_text(numerator)}/{_value_text(denominator)})"
    )


def _table(headers: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    output = StringIO()
    console = Console(file=output, width=120, force_terminal=False, color_system=None)
    table = Table(box=box.SIMPLE, show_edge=False, pad_edge=False, padding=(0, 0, 0, 1))
    for header in headers:
        table.add_column(header, overflow="fold")
    for row in rows:
        table.add_row(*row)
    console.print(table)
    return output.getvalue().rstrip()


def _summary_table(cohorts: list[dict[str, Any]]) -> str:
    rows = []
    for index, cohort in enumerate(cohorts, 1):
        first = cohort.get("first_pass") or {}
        usage = cohort.get("usage") or {}
        rows.append((
            str(index), _value_text(cohort.get("start")), _value_text(cohort.get("end")),
            _value_text(cohort.get("task_count")),
            _rate_text(first.get("rate"), first.get("count", 0), first.get("denominator", 0)),
            _value_text(cohort.get("recoveries_per_task")),
            _value_text(cohort.get("escalations_per_task")),
            _value_text(cohort.get("halt_count")),
            _value_text((usage.get("totals") or {}).get("cost")),
        ))
    return _table(("Cohort", "Start", "End", "Tasks", "First pass", "Rec/task", "Esc/task", "Halts", "Cost"), rows)


def _validator_table(cohort: Mapping[str, Any]) -> str:
    entries = []
    validators = cohort.get("validators") or {}
    for name, phases in validators.items():
        for phase, stats in phases.items():
            counts = stats.get("counts") or stats.get("severity_counts") or {}
            fresh = int(stats.get("denominator", stats.get("verdict_count", 0)) or 0)
            reused = int(stats.get("reused_count", 0) or 0)
            runs = int(stats.get("total_count", fresh + reused) or 0)
            entries.append((str(name), str(phase), runs, fresh, reused,
                            *(int(counts.get(k, 0) or 0) for k in ("pass", "warn", "blocker"))))
    runs_by_name: Counter[str] = Counter()
    for name, _, runs, *_ in entries:
        runs_by_name[name] += runs
    regular = [entry for entry in entries if runs_by_name[entry[0]] >= 5]
    small = [entry for entry in entries if runs_by_name[entry[0]] < 5]
    regular.sort(key=lambda e: (-(e[7] / e[3] if e[3] else -1), -e[2], e[0], e[1]))
    if small:
        regular.append((f"Other ({len({e[0] for e in small})} validators)", "-",
                        *(sum(e[i] for e in small) for i in range(2, 8))))
    rows = []
    for name, phase, runs, fresh, reused, passed, warned, blocked in regular:
        def verdict(count: int) -> str:
            return f"{count} ({_percent_text(count / fresh if fresh else None)})"
        rows.append((name, phase, str(runs), verdict(passed), verdict(warned),
                     verdict(blocked), str(reused)))
    return _table(("Validator", "Phase", "Runs", "Pass", "Warn", "Blocker", "Reused"), rows)


def _render_cohort(index: int, cohort: Mapping[str, Any]) -> list[str]:
    counts = Counter()
    for phases in (cohort.get("validators") or {}).values():
        for stats in phases.values():
            counts["blocker"] += int((stats.get("counts") or {}).get("blocker", 0))
            counts["fresh"] += int(stats.get("denominator", 0) or 0)
    blocker_rate = counts["blocker"] / counts["fresh"] if counts["fresh"] else None
    reviews = cohort.get("review_outcomes") or {}
    reviewed = reviews.get("reviewed", 0)
    usage = cohort.get("usage") or {}
    totals = usage.get("totals") or {}
    averages = usage.get("averages") or {}
    missing = usage.get("missing_counts") or {}
    task_count = int(cohort.get("task_count") or 0)
    rows = [(measure, _value_text(totals.get(measure)), _value_text(averages.get(measure)),
             f"{max(0, task_count - int(missing.get(measure, 0) or 0))}/{task_count}")
            for measure in USAGE_MEASURES]
    return [
        f"Cohort {index}",
        f"Bounds: start {_value_text(cohort.get('start'))}, end {_value_text(cohort.get('end'))}",
        f"Tasks: {task_count}; blocker {_rate_text(blocker_rate, counts['blocker'], counts['fresh'])}",
        "Review outcomes: "
        f"accepted {reviews.get('accepted', 0)}, amended {reviews.get('amended', 0)}, "
        f"discarded {reviews.get('discarded', 0)}, unreviewed {reviews.get('unreviewed', 0)}; "
        f"reviewed {reviewed} of {reviews.get('total', 0)}; acceptance rate "
        f"{_rate_text(reviews.get('acceptance_rate'), reviews.get('accepted', 0), reviewed)}",
        "Validators (runs include reused; verdict percentages exclude reused):",
        _validator_table(cohort),
        "Usage:",
        _table(("Measure", "Total", "Average", "Tasks with value"), rows),
    ]


def render_protocol_analysis_text(analysis: Mapping[str, Any]) -> str:
    """Render an analysis result as readable text.

    Cohort summaries and measures are tables; missing values are dashes.
    """
    cohorts = list(analysis.get("cohorts") or analysis.get("windows") or [])
    lines = [
        "Protocol analysis report",
        f"Basis: {analysis.get('basis', 'time-based periods, not protocol versions')}",
    ]
    note = analysis.get("note")
    if note:
        missing_note = analysis.get("missing_note")
        if missing_note and isinstance(analysis.get("missing"), Mapping):
            compact_note = "; ".join(_missing_fragments(analysis["missing"], cohorts, compact=True)) or "none"
            note = note.replace(f"Missing or unmatched: {missing_note}.", f"Missing or unmatched: {compact_note}.")
        lines.append(f"Note: {note}")
    lines.append("")

    lines.extend(["Cohort summary:", _summary_table(cohorts), ""])
    for index, cohort in enumerate(cohorts, start=1):
        lines.extend(_render_cohort(index, cohort))
        lines.append("")

    lines.append(ASSOCIATION_NOTE)
    return "\n".join(lines) + "\n"


def render_protocol_analysis_json(analysis: Mapping[str, Any]) -> str:
    """Render an analysis result as a stable, schema-named JSON document."""
    payload: dict[str, Any]
    if "schema" in analysis:
        payload = dict(analysis)
    else:
        payload = {"schema": SCHEMA, **analysis}
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def render_protocol_analysis(
    analysis: Mapping[str, Any], *, as_json: bool = False
) -> str:
    """Render an analysis result as text by default, or JSON when asked."""
    if as_json:
        return render_protocol_analysis_json(analysis)
    return render_protocol_analysis_text(analysis)


# Convenience aliases for callers naming the report or its renderings directly.
build_report = build_protocol_analysis_report
protocol_analysis_report = build_protocol_analysis_report
build_analysis_report = build_protocol_analysis_report
render_text = render_protocol_analysis_text
format_protocol_analysis_text = render_protocol_analysis_text
render_json = render_protocol_analysis_json
format_protocol_analysis_json = render_protocol_analysis_json
render_report = render_protocol_analysis
format_report = render_protocol_analysis
