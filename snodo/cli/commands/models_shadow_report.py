"""Read-only report for local model-selection shadow decisions."""

from pathlib import Path
import sys

from rich.console import Console
from rich.table import Table

from snodo.infrastructure.model_selection_shadow import DEFAULT_PATH, read_records, summarize

_SCHEMA_COMMAND = "models.shadow-report"


def _table(title: str, columns: tuple[str, ...], rows: list[tuple[object, ...]]) -> None:
    table = Table(title=title, show_header=True, header_style="bold")
    for column in columns:
        table.add_column(column, overflow="fold" if column == "Model" else "ellipsis")
    for row in rows:
        table.add_row(*(str(value) for value in row))
    Console(width=1000).print(table)


def models_shadow_report_command(
    activity: str | None = "recon", path: Path = DEFAULT_PATH, json_output: bool = False
) -> int:
    """Print or emit agreement aggregates for one or all recorded activities."""
    from snodo.cli.json_output import emit_error, emit_json

    records = read_records(path)
    known = {row.get("activity") for row in records}
    if activity is None:
        activities = _ordered_activities(known)
        if json_output:
            # The activities envelope is additive and always present, independent of log data.
            payload = _report_payload("recon", records)
            payload["activities"] = [_report_payload(name, records) for name in activities]
            return emit_json(payload)
        if not records:
            print("No model selection shadow records found.")
            return 0
        for index, name in enumerate(activities):
            if index:
                print()
            _print_activity_report(name, summarize(name, records=records))
        return 0

    if records and activity not in known:
        available = ", ".join(sorted(str(x) for x in known if x is not None)) or "(none)"
        message = f"unknown activity '{activity}'. Available activities: {available}"
        if json_output:
            return emit_error(_SCHEMA_COMMAND, message, 1)
        print(f"Error: {message}", file=sys.stderr)
        return 1

    report = summarize(activity, records=records)
    if json_output:
        return emit_json(_report_payload(activity, records))
    if not records:
        print("No model selection shadow records found.")
        return 0
    return _print_activity_report(activity, report)


def _ordered_activities(activities: set) -> list[str]:
    names = sorted(str(name) for name in activities if name is not None)
    return (["recon"] if "recon" in names else []) + [name for name in names if name != "recon"]


def _report_payload(activity: str, records: list) -> dict:
    from snodo.cli.json_output import schema_name

    report = summarize(activity, records=records)
    models = sorted(set(report["jev_picks"]) | set(report["scorer_picks"]))
    model_rows = [
        {
            "model": model,
            "jev_picks": report["jev_picks"].get(model, 0),
            "scorer_picks": report["scorer_picks"].get(model, 0),
        }
        for model in models
    ]
    return {
        "schema": schema_name(_SCHEMA_COMMAND),
        "ok": True,
        "activity": activity,
        "decisions": report["total_decisions"],
        "agreement_counts": report["agreement_counts"],
        "agreement_rate": report["agreement_rate"],
        "abstain_reasons": report["abstain_reasons"],
        "models": model_rows,
        "candidate_wins": report["candidate_wins"],
        "mean_top_probability": report["mean_top_probability"],
        "task_size_buckets": report["task_size_buckets"],
    }


def _print_activity_report(activity: str, report: dict) -> int:
    counts = report["agreement_counts"]
    decisions = report["total_decisions"]
    models = sorted(set(report["jev_picks"]) | set(report["scorer_picks"]))
    model_rows = [
        {
            "model": model,
            "jev_picks": report["jev_picks"].get(model, 0),
            "scorer_picks": report["scorer_picks"].get(model, 0),
        }
        for model in models
    ]
    print(f"Activity: {activity} ({decisions} decisions)")
    rate = report["agreement_rate"]
    print(f"Agreement rate: {rate:.1%}" if rate is not None else "Agreement rate: no comparisons yet")
    _table("Agreement outcomes", ("Outcome", "Count"), [
        (name, counts[name]) for name in ("agree", "disagree", "abstain", "no_jev")
    ])
    _table("Model picks", ("Model", "Jev picks", "Scorer picks"), [
        (row["model"], row["jev_picks"], row["scorer_picks"]) for row in model_rows
    ])
    _table("Candidate wins", ("Model", "Wins"), sorted(report["candidate_wins"].items()))
    mean_probability = report["mean_top_probability"]
    print(f"Mean top probability: {mean_probability:.1%}" if mean_probability is not None else "Mean top probability: unavailable")
    buckets = report["task_size_buckets"]
    if buckets:
        bucket_rows = []
        for bucket, values in buckets.items():
            probability = values["mean_top_probability"]
            winners = ", ".join(f"{model}: {count}" for model, count in sorted(values["winners"].items()))
            bucket_rows.append((bucket, values["decisions"], winners or "—", f"{probability:.1%}" if probability is not None else "—"))
        _table("Picks by task text size", ("Characters", "Decisions", "Winners", "Mean top probability"), bucket_rows)
    reasons = report["abstain_reasons"]
    if reasons:
        _table("Scorer abstain reasons", ("Reason", "Count"), sorted(reasons.items()))
    return 0
