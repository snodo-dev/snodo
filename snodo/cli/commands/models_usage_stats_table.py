"""Human-readable rendering for model usage statistics."""


def render_usage_stats(stats: dict) -> str:
    """Render usage statistics without consulting external state."""
    role = stats.get("role", "unknown")
    days = stats.get("window_days", 0)
    lines = [f"Model usage for {role} (last {days} days):"]
    if stats.get("empty"):
        lines.append(f"No usage records matched {role} in the last {days} days.")
        return "\n".join(lines)

    overall = stats.get("overall", {})
    validations = stats.get("validations", {})
    summary = [
        ("Calls", f"{overall.get('calls', 0):,}"),
        ("Input tokens", f"{overall.get('input_tokens', 0):,}"),
        ("Cache hit", f"{overall.get('cache_hit_pct', 0):.1f}%"),
        ("Model time", f"{overall.get('model_seconds', 0):.1f}s"),
        ("Validations", f"{validations.get('count', 0):,}"),
        ("Turns median / p90", f"{validations.get('turns_median', 0):g} / {validations.get('turns_p90', 0):g}"),
        ("Seconds median / p90", f"{validations.get('seconds_median', 0):.1f}s / {validations.get('seconds_p90', 0):.1f}s"),
        ("First / last input tokens median", f"{validations.get('first_input_tokens_median', 0):,} / {validations.get('last_input_tokens_median', 0):,}"),
        (f"Long validations (>{validations.get('long_validation_turns', 30)} turns)", f"{validations.get('time_in_long_validations_pct', 0):.1f}% of time"),
    ]
    label_width = max(len(label) for label, _ in summary)
    lines.extend(f"  {label:<{label_width}}  {value}" for label, value in summary)

    routes = []
    for route in stats.get("routes", []):
        routes.append((
            f"{route.get('provider', 'n/a')}/{route.get('served_model', 'n/a')}",
            f"{route.get('calls', 0):,}",
            f"{route.get('validations', 0):,}",
            f"{route.get('turns_median', 0):g}",
            f"{route.get('seconds_median', 0):.1f}",
            f"{route.get('output_tokens_per_second', 0):.1f}",
            f"{route.get('time_share_pct', 0):.1f}%",
        ))
    headers = ("route", "calls", "valid.", "turns med", "sec med", "out tok/s", "time %")
    widths = [max(len(headers[i]), *(len(row[i]) for row in routes)) for i in range(len(headers))]
    lines.append("")
    lines.append("  " + "  ".join(header.ljust(widths[i]) if i == 0 else header.rjust(widths[i]) for i, header in enumerate(headers)))
    for row in routes:
        lines.append("  " + "  ".join(value.ljust(widths[i]) if i == 0 else value.rjust(widths[i]) for i, value in enumerate(row)))
    return "\n".join(lines)
