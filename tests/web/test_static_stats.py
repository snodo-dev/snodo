from pathlib import Path


SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "stats.js"


def test_stats_view_registers_requests_endpoint_and_formats_missing_values() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "window.snodoViews.stats" in source
    assert '`/api/stats?days=${selectedDays}`' in source
    assert '"n/a"' in source
    assert '"not recorded"' in source
    assert "textContent" in source
    assert "innerHTML" not in source
    assert "[7, 30, 90]" in source
    assert 'model.first_token_seconds === null' in source


def test_stats_view_contains_daily_chart_table_and_expected_columns() -> None:
    source = SCRIPT.read_text(encoding="utf-8").replace("\n", " ")
    for feature in ("Daily tokens", "stats-chart", "By model", "Cache hit", "Tok/s", "Avg call", "First token", "Landed", "First try"):
        assert feature in source
