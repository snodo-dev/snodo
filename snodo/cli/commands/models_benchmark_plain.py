"""Collect one plain benchmark sample and map it to a table row."""

import sys


def plain_result_row(model: str, result: dict) -> dict:
    """Map a plain benchmark result to a table row."""
    return {
        "model": model,
        "context_tokens": None,
        "cache": None,
        "time_to_first_token": result.get("time_to_first_token"),
        "decode_tok_per_sec": result.get("decode_tok_per_sec"),
        "overall_tok_per_sec": result.get("overall_tok_per_sec"),
    }


def collect_plain_sample(model, prompt, call, on_row=None):
    """Make one plain call and return ``(results, samples)``.

    A failed call is recorded as a failed sample, reported on stderr, and
    never raised so one model's failure cannot stop a multi-model run.
    """
    results = []
    samples = []
    try:
        result = call(model, prompt)
    except Exception as exc:
        message = str(exc)
        print(f"Benchmark call failed: {message}", file=sys.stderr)
        samples.append({"run": 1, "ok": False, "error": message})
        return results, samples

    results.append(result)
    samples.append({"run": 1, "ok": True, **result})
    if on_row is not None:
        on_row(plain_result_row(model, result))
    return results, samples
