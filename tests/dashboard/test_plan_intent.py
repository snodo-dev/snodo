"""Tests for the plan intent modal."""

import asyncio
from datetime import datetime, timezone

from textual.app import App, ComposeResult
from textual.widgets import Markdown

from snodo.dashboard.plan_intent import PlanIntentScreen


class _Host(App):
    def compose(self) -> ComposeResult:
        yield from ()


def test_plan_intent_screen_shows_summary_and_full_long_intent():
    intent = "A detailed purpose sentence. " * 300
    plan = {
        "name": "release-plan", "intent": intent,
        "tasks": {"done": "completed", "todo": "pending"},
        "delivery": "not_in_main", "queue": "nightly",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            screen = PlanIntentScreen(plan)
            app.push_screen(screen)
            await pilot.pause()
            header = screen.query_one("#plan-intent-header").render().plain
            body = screen.query_one("#plan-intent-markdown", Markdown)
            assert "release-plan" in header and "1/2 done" in header
            assert "not in main" in header and "nightly" in header and "just now" in header
            assert body._markdown == intent
            assert body._open_links is False
            assert screen.plan["intent"] == intent
            await pilot.press("escape")
            await pilot.pause()
            assert not isinstance(app.screen, PlanIntentScreen)

    asyncio.run(run())


def test_plan_intent_screen_shows_fallback_for_empty_intent():
    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            screen = PlanIntentScreen({"name": "empty-plan", "intent": ""})
            app.push_screen(screen)
            await pilot.pause()
            body = screen.query_one("#plan-intent-markdown", Markdown)
            assert body._markdown == "No intent provided."

    asyncio.run(run())
