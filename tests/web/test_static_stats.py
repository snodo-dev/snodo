from pathlib import Path


SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "stats.js"


def test_stats_view_registers_requests_endpoint_and_formats_missing_values() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "window.snodoViews.stats" in source
    assert '`/api/stats?days=${selectedDays}`' in source
    assert '"n/a"' in source
    assert "textContent" in source
    assert "innerHTML" not in source
    assert "[7, 30, 90]" in source
    assert "first_token" not in source
    assert "First token" not in source
    assert "not recorded" not in source


def test_stats_view_uses_server_cache_rate_and_estimated_cost() -> None:
    source = SCRIPT.read_text(encoding="utf-8").replace("\n", " ")
    assert '["Cache hit rate", totals.cache_hit_pct, 1]' in source
    assert '["Est. cost", totals.cost, 2]' in source
    assert "cache_read_tokens" not in source
    assert 'title: "Est. cost"' in source
    assert "model.cost == null" in source
    assert "estimated_cost_calls" in source
    assert "models.dev rates" in source
    assert "recorded cost of calls that have one" in source


def test_stats_view_hides_columns_without_data() -> None:
    source = SCRIPT.read_text(encoding="utf-8").replace("\n", " ")
    assert "column.always || models.some(column.present)" in source
    assert "Number(model.landed) > 0" in source
    assert "present: () => hasLanded" in source
    for field in ("cache_hit_pct", "output_tokens_per_second", "median_call_seconds", "cost"):
        assert f"present: (model) => model.{field} != null" in source
    for title in ("Model", "Calls", "Input", "Output"):
        assert f'{{ title: "{title}", value: (model) =>' in source
    assert source.count("always: true") == 4


def test_stats_view_contains_daily_chart_table_and_expected_columns() -> None:
    source = SCRIPT.read_text(encoding="utf-8").replace("\n", " ")
    for feature in ("Daily tokens", "stats-chart", "By model", "Cache hit", "Tok/s", "Avg call", "Est. cost", "Landed", "First try"):
        assert feature in source
