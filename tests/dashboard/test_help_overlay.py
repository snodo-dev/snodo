"""Headless tests for the dashboard help overlay."""

import asyncio

from textual.app import App, ComposeResult

from snodo.dashboard.help_overlay import HelpScreen


class _HelpHost(App):
    def compose(self) -> ComposeResult:
        yield from ()


def test_help_overlay_content_and_dismiss_keys():
    async def run():
        app = _HelpHost()
        async with app.run_test() as pilot:
            for key in ("?", "escape", "q"):
                app.push_screen(HelpScreen())
                await pilot.pause()
                assert isinstance(app.screen, HelpScreen)
                content = " ".join(str(widget.render()) for widget in app.screen.query("Static"))
                for text in (
                    "Now / Plans / Delivery / Gate / Stats / Config / Protocol", "6", "7", "Protocol", "Cycle Delivery or Stats window", "Switch project", "Move selection", "Open task details on a task row",
                    "Open in-flight or finished task, recon (Now), or plan intent (Plans)",
                    "Filter", "Paste a job id (j_...) or recon id (rec_...) and press Enter to watch; Esc closes", "Freeze the display", "Refresh", "Change theme",
                    "Open web dashboard", "Quit", "Idle, Running, or Waiting on you",
                    "one task", "model chosen", "who decided", "how likely",
                ):
                    assert text in content
                await pilot.press(key)
                await pilot.pause()
                assert not isinstance(app.screen, HelpScreen)
                assert app.is_running

    asyncio.run(run())
