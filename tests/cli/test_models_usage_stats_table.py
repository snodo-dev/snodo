from snodo.cli.commands.models_usage_stats_table import render_usage_stats


def _stats():
    return {
        "role": "validator:adr", "window_days": 14, "empty": False,
        "overall": {"calls": 12345, "input_tokens": 987654, "cache_hit_pct": 12.5, "model_seconds": 65.4},
        "validations": {"count": 1234, "turns_median": 3, "turns_p90": 8,
                         "seconds_median": 2.5, "seconds_p90": 12.3,
                         "first_input_tokens_median": 4500, "last_input_tokens_median": 9000,
                         "long_validation_turns": 30, "time_in_long_validations_pct": 7.5},
        "routes": [
            {"provider": "openai", "served_model": "model-a", "calls": 12345, "validations": 1234,
             "turns_median": 3, "seconds_median": 2.5, "output_tokens_per_validation_median": 100,
             "output_tokens_per_second": 45.6, "time_share_pct": 75.0},
            {"provider": "anthropic", "served_model": "model-b", "calls": 12, "validations": 4,
             "turns_median": 2, "seconds_median": 1.0, "output_tokens_per_validation_median": 50,
             "output_tokens_per_second": 9.2, "time_share_pct": 25.0},
        ],
    }


def test_populated_renders_aligned_routes_and_formatted_counts():
    text = render_usage_stats(_stats())
    lines = text.splitlines()
    assert "12,345" in text and "987,654" in text and "1,234" in text
    first = next(i for i, line in enumerate(lines) if "openai/model-a" in line)
    second = next(i for i, line in enumerate(lines) if "anthropic/model-b" in line)
    assert second == first + 1
    assert lines[first].index("12,345") + len("12,345") == lines[second].index("12") + len("12")
    assert "sec med" in text and "out tok/s" in text


def test_empty_has_friendly_message():
    stats = {"role": "coder", "window_days": 7, "empty": True}
    assert render_usage_stats(stats) == (
        "Model usage for coder (last 7 days):\n"
        "No usage records matched coder in the last 7 days."
    )


def test_render_is_deterministic():
    stats = _stats()
    assert render_usage_stats(stats) == render_usage_stats(stats)
