from snodo.dashboard.widgets.stats_view import render_stats


def test_render_stats_totals_chart_table_formats_and_notes():
    text = render_stats({
        "window_days": 7,
        "totals": {"calls": 1234, "input_tokens": 12000, "output_tokens": 3456,
                   "cache_read_tokens": 6000, "cost": 1.2},
        "by_day": [{"date": "2026-12-08", "input_tokens": 100, "output_tokens": 50}],
        "models": [{"model": "model-a", "calls": 1234, "input_tokens": 12000,
                    "output_tokens": 3456, "cache_hit_pct": 50, "output_tokens_per_second": 12.34,
                    "median_call_seconds": 1.25, "first_token_seconds": None, "cost": 1.2,
                    "landed": 2, "first_try_rate": 0.5}],
        "notes": ["Timing note"],
    })
    assert "Stats · 7d" in text
    assert "1,234 calls · 12,000 input tokens · 3,456 output tokens · 50.0% cache hit rate · 1.20 cost" in text
    assert "Daily tokens" in text and "█" in text and "▓" in text and "12-08" in text
    assert "Model | Calls | Input | Output | Cache hit | Tok/s | Avg call | First token | Cost | Landed | First try" in text
    assert "model-a | 1,234 | 12,000 | 3,456 | 50.0% | 12.3 | 1.2s | not recorded | 1.20 | 2 | 50.0%" in text
    assert "Timing note" in text


def test_render_stats_missing_values_and_empty_window():
    text = render_stats({"window_days": 30, "totals": {}, "models": [{"model": "empty"}], "by_day": [], "notes": []})
    assert "No model usage recorded in the last 30 days." in text
    assert "empty | n/a | n/a | n/a | n/a | n/a | n/a | not recorded | n/a | n/a | n/a" in text
