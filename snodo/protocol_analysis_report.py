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
dash. Every rendered rate carries its numerator and denominator beside it so an
empty denominator cannot be mistaken for a zero rate.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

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


def _average_text(value: Any, numerator: Any, denominator: Any, unit: str) -> str:
    rendered = "-" if value is None else f"{value:.2f}"
    return (
        f"{rendered} per task "
        f"({_value_text(numerator)}/{_value_text(denominator)} {unit})"
    )


def _validator_totals(cohort: Mapping[str, Any]) -> dict[str, Any]:
    counts = {"pass": 0, "warn": 0, "blocker": 0}
    denominator = 0
    validators = cohort.get("validators") or {}
    if isinstance(validators, Mapping):
        for phases in validators.values():
            if not isinstance(phases, Mapping):
                continue
            for stats in phases.values():
                if not isinstance(stats, Mapping):
                    continue
                stats_counts = stats.get("counts") or stats.get("severity_counts") or {}
                for severity in counts:
                    value = stats_counts.get(severity, 0)
                    if isinstance(value, (int, float)) and not isinstance(value, bool):
                        counts[severity] += int(value)
                raw_denominator = stats.get("denominator", stats.get("verdict_count"))
                if not isinstance(raw_denominator, (int, float)) or isinstance(
                    raw_denominator, bool
                ):
                    raw_denominator = sum(
                        int(stats_counts.get(severity, 0) or 0) for severity in counts
                    )
                denominator += int(raw_denominator)
    rates = {
        severity: (counts[severity] / denominator if denominator else None)
        for severity in counts
    }
    return {"counts": counts, "denominator": denominator, "rates": rates}


def _bounds_text(start: Any, end: Any) -> str:
    return f"start {_value_text(start)}, end {_value_text(end)}"


def _render_cohort(index: int, cohort: Mapping[str, Any]) -> list[str]:
    task_count = int(cohort.get("task_count") or 0)
    lines = [
        f"Cohort {index}",
        f"  Bounds: {_bounds_text(cohort.get('start'), cohort.get('end'))}",
        f"  Tasks: {task_count}",
    ]

    totals = _validator_totals(cohort)
    counts = totals["counts"]
    denominator = totals["denominator"]
    lines.append(
        "  Validator rates: "
        f"blocker {_rate_text(totals['rates']['blocker'], counts['blocker'], denominator)}, "
        f"warn {_rate_text(totals['rates']['warn'], counts['warn'], denominator)}, "
        f"pass {_rate_text(totals['rates']['pass'], counts['pass'], denominator)}"
    )

    reviews = cohort.get("review_outcomes") or {}
    reviewed = reviews.get("reviewed", 0)
    total_units = reviews.get("total", 0)
    lines.append(
        "  Review outcomes: "
        f"accepted {reviews.get('accepted', 0)}, "
        f"amended {reviews.get('amended', 0)}, "
        f"discarded {reviews.get('discarded', 0)}, "
        f"unreviewed {reviews.get('unreviewed', 0)}; "
        f"reviewed {reviewed} of {total_units}; "
        "acceptance rate "
        f"{_rate_text(reviews.get('acceptance_rate'), reviews.get('accepted', 0), reviewed)}"
    )

    validators = cohort.get("validators") or {}
    if not isinstance(validators, Mapping) or not validators:
        lines.append("  Validators: none")
    else:
        for validator_id in sorted(validators):
            phases = validators[validator_id]
            if not isinstance(phases, Mapping):
                continue
            for phase in sorted(phases):
                stats = phases[phase]
                if not isinstance(stats, Mapping):
                    continue
                severity_counts = stats.get("counts") or stats.get("severity_counts") or {}
                stats_denominator = stats.get("denominator", stats.get("verdict_count", 0))
                lines.append(
                    f"  Validator {validator_id} ({phase}): "
                    f"pass {severity_counts.get('pass', 0)}, "
                    f"warn {severity_counts.get('warn', 0)}, "
                    f"blocker {severity_counts.get('blocker', 0)}; "
                    "pass rate "
                    f"{_rate_text(stats.get('pass_rate'), severity_counts.get('pass', 0), stats_denominator)}, "
                    "warn rate "
                    f"{_rate_text(stats.get('warn_rate'), severity_counts.get('warn', 0), stats_denominator)}, "
                    "blocker rate "
                    f"{_rate_text(stats.get('blocker_rate'), severity_counts.get('blocker', 0), stats_denominator)}; "
                    f"reused {stats.get('reused_count', 0)} of total {stats.get('total_count', 0)}"
                )

    first_pass = cohort.get("first_pass") or {}
    lines.append(
        "  First pass: "
        f"{_rate_text(first_pass.get('rate'), first_pass.get('count', 0), first_pass.get('denominator', 0))}; "
        f"unknown {first_pass.get('unknown_count', 0)}"
    )

    lines.append(
        "  Recoveries: "
        f"{_value_text(cohort.get('recoveries', 0))} total, "
        f"{_average_text(cohort.get('recoveries_per_task'), cohort.get('recoveries', 0), task_count, 'tasks')}; "
        f"unknown {cohort.get('recovery_unknown_count', 0)}"
    )
    lines.append(
        "  Escalations: "
        f"{_value_text(cohort.get('escalations', 0))} total, "
        f"{_average_text(cohort.get('escalations_per_task'), cohort.get('escalations', 0), task_count, 'tasks')}"
    )

    halts = cohort.get("halts") or {}
    fault_numerator = halts.get(
        "environment_faults", cohort.get("environment_fault_count", 0)
    )
    fault_denominator = halts.get("denominator", cohort.get("halt_count", 0))
    lines.append(
        "  Halts: "
        f"{_value_text(cohort.get('halt_count', halts.get('count', 0)))}; "
        "environment faults "
        f"{_rate_text(cohort.get('environment_fault_share'), fault_numerator, fault_denominator)}"
    )

    usage = cohort.get("usage") or {}
    totals_usage = usage.get("totals") or {}
    averages_usage = usage.get("averages") or {}
    missing_counts = usage.get("missing_counts") or {}
    lines.append(
        f"  Usage: calls {_value_text(totals_usage.get('calls', 0))}; "
        f"tasks with missing values {usage.get('tasks_with_missing_values', 0)}"
    )
    for measure in USAGE_MEASURES:
        missing = int(missing_counts.get(measure, 0) or 0)
        known = max(0, task_count - missing)
        lines.append(
            f"  Usage {measure}: total {_value_text(totals_usage.get(measure))}, "
            f"average {_value_text(averages_usage.get(measure))} "
            f"(known {known}/{task_count}, missing {missing})"
        )
    return lines


def render_protocol_analysis_text(analysis: Mapping[str, Any]) -> str:
    """Render an analysis result as readable text.

    Each cohort has its own section with bounds, task count and measures. A
    ``None`` value is a dash, every rate shows its denominator, and the closing
    line reads the numbers as an association between a period and outcomes.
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
