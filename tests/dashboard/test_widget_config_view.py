import asyncio

from textual.app import App, ComposeResult
from textual.widgets import Static

from snodo.dashboard.widgets.config_view import ConfigView


class _Host(App):
    def compose(self) -> ComposeResult:
        yield ConfigView()


def _text(pilot) -> str:
    return str(pilot.app.query_one("#config-text", Static).render())


def _configured_projection() -> dict:
    return {
        "available": True,
        "model_selection": {
            "configured": True,
            "selector": "jev",
            "objective": "cost",
            "applied_to": ["coder", "validators"],
            "scorer": "shadow",
        },
        "llm": {
            "coder": {
                "max_tool_turns": 12,
                "timeout_seconds": 900,
                "silence_timeout_seconds": 120,
            },
            "validator": {"max_tool_turns": 3},
        },
    }


def test_config_view_renders_configured_projection_as_aligned_text():
    async def run():
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(ConfigView)
            view.update_data(_configured_projection())
            text = _text(pilot)
            assert "Model selection" in text
            assert "selector" in text and "jev" in text
            assert "objective" in text and "cost" in text
            assert "applied_to" in text and "coder, validators" in text
            assert "scorer" in text and "shadow" in text
            assert "Coder" in text and "max_tool_turns" in text and "12" in text
            assert "timeout_seconds" in text and "900" in text
            assert "silence_timeout_seconds" in text and "120" in text
            assert "Validator" in text and "3" in text
            assert "Not configured" not in text
            setting_lines = [line for line in text.splitlines() if line.startswith("  ")]
            assert len(setting_lines) == 8
            assert all(
                line[25:27] == "  " and line[2:25].strip() and line[27:].strip()
                for line in setting_lines
            )
    asyncio.run(run())


def test_config_view_renders_defaults():
    async def run():
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(ConfigView)
            view.update_data({
                "available": True,
                "model_selection": {"configured": False},
                "llm": {
                    "coder": {
                        "max_tool_turns": 6,
                        "timeout_seconds": 1800,
                        "silence_timeout_seconds": 600,
                    },
                    "validator": {"max_tool_turns": 6},
                },
            })
            text = _text(pilot)
            assert "Model selection" in text
            assert "Not configured" in text
            assert "6" in text and "1800" in text and "600" in text
    asyncio.run(run())


def test_config_view_renders_not_configured_without_stale_selection_fields():
    async def run():
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(ConfigView)
            view.update_data({
                "available": True,
                "model_selection": {"configured": False},
                "llm": {
                    "coder": {
                        "max_tool_turns": 8,
                        "timeout_seconds": 300,
                        "silence_timeout_seconds": 30,
                    },
                    "validator": {"max_tool_turns": 2},
                },
            })
            text = _text(pilot)
            assert "Not configured" in text
            assert "selector" not in text and "objective" not in text
            assert "scorer" not in text and "applied_to" not in text
            assert "8" in text and "300" in text and "30" in text and "2" in text
    asyncio.run(run())


def test_config_view_renders_unavailable_reason_only():
    async def run():
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(ConfigView)
            view.update_data({
                "available": False,
                "reason": "User configuration is unavailable.",
            })
            text = _text(pilot)
            assert text == "User configuration is unavailable."
            assert "Model selection" not in text
            assert "Coder" not in text
    asyncio.run(run())


def test_config_view_update_replaces_text():
    async def run():
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(ConfigView)
            view.update_data(_configured_projection())
            assert "jev" in _text(pilot) and "900" in _text(pilot)
            view.update_data({
                "available": True,
                "model_selection": {"configured": False},
                "llm": {
                    "coder": {
                        "max_tool_turns": 4,
                        "timeout_seconds": 60,
                        "silence_timeout_seconds": 15,
                    },
                    "validator": {"max_tool_turns": 1},
                },
            })
            text = _text(pilot)
            assert "Not configured" in text
            assert "4" in text and "60" in text and "15" in text and "1" in text
            assert "jev" not in text and "shadow" not in text and "900" not in text
            view.update_data({"available": False, "reason": "User configuration is unavailable."})
            assert _text(pilot) == "User configuration is unavailable."
    asyncio.run(run())
