"""Tests for plain-text terminal Delivery rendering."""

from snodo.dashboard.widgets.delivery_view import render_delivery


def test_delivery_renders_headline_cards_and_charts():
    text = render_delivery({
        "window_days": 7, "projects": [{"name": "demo"}],
        "totals": {
            "landed": 3, "plans_not_in_main": 2, "median_flow_seconds": 120,
            "first_try_rate": 2 / 3, "efficiency": .75, "flow_load": 1,
            "by_type": {"feature": {"landed": 2}, "defect": {"landed": 1}},
            "by_week": [{"week_start": "2026-12-07", "feature": 2, "defect": 1}],
        },
        "by_day": [{"date": "2026-12-08", "landed": 3}],
    })
    assert "3 tasks landed in the last 7 days, typically in 2 min, 67% on the first try." in text
    for label in ("Flow velocity", "Flow time", "Flow efficiency", "Flow load", "Flow distribution"):
        assert label in text
    assert "Landed per day" in text and "12-08" in text
    assert "Velocity by week" in text and "[feature]" in text and "[defect]" in text
    assert "2 plans not in main yet" in text


def test_empty_window_and_missing_figures_show_na():
    text = render_delivery({"window_days": 30, "projects": [], "totals": {}, "by_day": []})
    assert "n/a tasks landed" in text
    assert "No landed work in this window" in text
    assert "No weekly data" in text
    assert "Flow time\nn/a" in text
    assert "Flow efficiency\nn/a" in text
