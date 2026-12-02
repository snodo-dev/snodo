"""Read-only report for local model-selection shadow decisions."""

from pathlib import Path

from snodo.infrastructure.model_selection_shadow import DEFAULT_PATH, read_records, summarize


def models_shadow_report_command(activity: str = "recon", path: Path = DEFAULT_PATH) -> int:
    """Print aggregate Jev/scorer agreement for one activity."""
    records = read_records(path)
    if not records:
        print("No model selection shadow records found.")
        return 0
    known = {row.get("activity") for row in records}
    if activity not in known:
        import sys
        available = ", ".join(sorted(str(x) for x in known if x is not None)) or "(none)"
        print(f"Error: unknown activity '{activity}'. Available activities: {available}", file=sys.stderr)
        return 1
    report = summarize(activity, records=records)
    counts = report["agreement_counts"]
    decisions = sum(counts.values())
    print(f"Activity: {activity} ({decisions} decisions)")
    print("Agreement: " + ", ".join(f"{name}={counts[name]}" for name in ("agree", "disagree", "abstain", "no_jev")))
    rate = report["agreement_rate"]
    print(f"Agreement rate: {rate:.1%}" if rate is not None else "Agreement rate: no comparisons yet")
    print("Model                 Jev  Scorer")
    models = sorted(set(report["jev_picks"]) | set(report["scorer_picks"]))
    for model in models:
        print(f"{model:<21} {report['jev_picks'].get(model, 0):>3}  {report['scorer_picks'].get(model, 0):>6}")
    return 0
