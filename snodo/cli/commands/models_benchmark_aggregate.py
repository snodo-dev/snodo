"""Combine concurrent benchmark sessions into one result dict."""

_RATE_FIELDS = (
    "time_to_first_token",
    "decode_tok_per_sec",
    "overall_tok_per_sec",
)


def _mean_present(results: list, key: str):
    values = [r[key] for r in results if r.get(key) is not None]
    if not values:
        return None
    return sum(values) / len(values)


def aggregate_sessions(results, requested):
    """Summarise successful per-session benchmark results.

    The per-session rates are averaged over the sessions that reported a
    value. Combined throughput sums the sessions' output tokens and divides
    by the longest wall time among them. Returns ``None`` when there are no
    results and never mutates the inputs.
    """
    if not results:
        return None

    aggregated = dict(results[0])
    for key in _RATE_FIELDS:
        aggregated[key] = _mean_present(results, key)

    output_tokens = [
        r.get("output_tokens")
        for r in results
        if r.get("output_tokens") is not None
    ]
    wall_seconds = [
        r.get("wall_seconds")
        for r in results
        if r.get("wall_seconds") is not None
    ]
    total_tok_per_sec = None
    if output_tokens and wall_seconds:
        longest_wall = max(wall_seconds)
        if longest_wall > 0:
            total_tok_per_sec = sum(output_tokens) / longest_wall

    aggregated["sessions"] = requested
    aggregated["sessions_ok"] = len(results)
    aggregated["total_tok_per_sec"] = total_tok_per_sec
    return aggregated
