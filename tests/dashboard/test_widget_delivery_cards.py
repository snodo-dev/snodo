"""Tests for the unmounted Delivery headline cards widget."""

import asyncio

from textual.app import App, ComposeResult
from textual.widgets import Static

from snodo.dashboard.widgets.delivery_cards import DeliveryCards, delivery_cards


_DATA = {
    "window_days": 7,
    "totals": {
        "landed": 12,
        "median_flow_seconds": 45,
        "first_try_rate": 0.76,
        "efficiency": 0.52,
        "flow_load": 2,
        "plans_not_in_main": 3,
    },
}


def test_delivery_cards_format_six_values_in_expected_order():
    cards = delivery_cards(_DATA)
    assert [card["label"] for card in cards] == [
        "Landed", "Typical flow time", "First try", "Efficiency", "Flow load", "Not in main yet"
    ]
    assert [card["value"] for card in cards] == ["12", "45s", "76%", "52%", "2", "3"]
    assert "last 7 days" in cards[0]["note"]
    assert "started" in cards[4]["note"] and "not landed" in cards[4]["note"]
    assert "merged into main" in cards[5]["note"]


def test_missing_totals_use_em_dash():
    assert [card["value"] for card in delivery_cards({"totals": {}})] == ["—"] * 6


class _App(App):
    def compose(self) -> ComposeResult:
        yield DeliveryCards(_DATA)


def test_delivery_cards_mount_and_update():
    async def run():
        app = _App()
        async with app.run_test() as pilot:
            widget = app.query_one(DeliveryCards)
            widget.update_data({"window_days": 14, "totals": {"landed": 4}})
            assert len(app.query(".delivery-card")) == 6
            assert app.query_one("#delivery-card-0 .delivery-value", Static).render().plain == "4"
            await pilot.pause()

    asyncio.run(run())
