import asyncio

from textual.app import App, ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from snodo.dashboard.widgets.protocol_view import ProtocolView


class _Host(App):
    def compose(self) -> ComposeResult:
        yield ProtocolView()


def _text(pilot) -> str:
    return str(pilot.app.query_one("#protocol-text", Static).render())


def _values(text: str, label: str) -> list[str]:
    marker = f"{label}:"
    values = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(marker):
            values.append(stripped[len(marker):].strip())
    return values


def _snapshot() -> dict:
    return {
        "protocol": {
            "id": "demo-protocol",
            "name": "Demo Protocol",
            "version": "1.2.3",
            "initial_mode": "producer",
            "effective_delivery": "local_merge",
            "disagreement_policy": "majority",
        },
        "modes": [
            {
                "id": "producer",
                "name": "Producer Mode",
                "tools": ["edit", "read", "test"],
                "concurrency": 3,
                "validators": ["security", "quality"],
            },
            {
                "id": "review",
                "name": "Review Mode",
                "tools": ["read"],
                "concurrency": 1,
                "validators": ["quality"],
            },
        ],
        "validators": [
            {
                "id": "security",
                "type": "security",
                "phase": "pre_execute",
                "scope": "task",
                "severity_cap": "blocker",
                "tools": ["read_file", "list_files"],
                "check_tool_access": True,
                "criteria": [
                    "Check secrets are never printed or logged",
                    "Validate input sanitization",
                ],
                "modes": ["producer"],
            },
            {
                "id": "quality",
                "type": "quality",
                "phase": "post_execute",
                "scope": "wave",
                "severity_cap": None,
                "tools": [],
                "check_tool_access": False,
                "criteria": ["Run the tests"],
                "modes": ["producer", "review"],
            },
        ],
        "execution": {
            "max_retries": 3,
            "branch_ttl_days": 7,
            "max_recovery_depth": 3,
            "max_total_fix_attempts": 10,
            "branch_prefix": "task",
            "delivery": "local_merge",
            "auto_merge": False,
            "parallel_runs": 2,
            "non_blocking": True,
        },
    }


def test_protocol_view_renders_all_sections_and_key_values():
    async def run():
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(ProtocolView)
            assert isinstance(view, VerticalScroll)
            view.update_data(_snapshot())
            text = _text(pilot)
            for heading in ("Protocol", "Modes", "Validators", "Execution"):
                assert heading in text
            assert "demo-protocol" in _values(text, "id")
            assert "Demo Protocol" in _values(text, "name")
            assert "1.2.3" in _values(text, "version")
            assert "producer" in _values(text, "initial_mode")
            assert "local_merge" in _values(text, "effective_delivery")
            assert "majority" in _values(text, "disagreement_policy")
            assert "Producer Mode" in _values(text, "name")
            assert "Review Mode" in _values(text, "name")
            assert "edit, read, test" in _values(text, "tools")
            assert "3" in _values(text, "concurrency")
            assert "security, quality" in _values(text, "validators")
            assert "security" in _values(text, "type")
            assert "pre_execute" in _values(text, "phase")
            assert "post_execute" in _values(text, "phase")
            assert "task" in _values(text, "scope")
            assert "blocker" in _values(text, "severity_cap")
            assert "read_file, list_files" in _values(text, "tools")
            assert "yes" in _values(text, "check_tool_access")
            assert "producer, review" in _values(text, "modes")
            assert "Check secrets are never printed or logged" in text
            assert "Validate input sanitization" in text
            assert _values(text, "max_retries") == ["3"]
            assert _values(text, "branch_ttl_days") == ["7"]
            assert _values(text, "max_recovery_depth") == ["3"]
            assert _values(text, "max_total_fix_attempts") == ["10"]
            assert _values(text, "branch_prefix") == ["task"]
            assert _values(text, "delivery") == ["local_merge"]
            assert _values(text, "auto_merge") == ["no"]
            assert _values(text, "parallel_runs") == ["2"]
            assert _values(text, "non_blocking") == ["yes"]
    asyncio.run(run())


def test_protocol_view_empty_sections_and_lists_show_none():
    async def run():
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(ProtocolView)
            view.update_data({
                "protocol": {"id": "empty"},
                "modes": [],
                "validators": [],
                "execution": {},
            })
            text = _text(pilot)
            assert "Modes\n  none" in text
            assert "Validators\n  none" in text
            assert "empty" in _values(text, "id")
            view.update_data({
                "protocol": {"id": "some"},
                "modes": [{
                    "id": "m", "name": "M", "tools": [],
                    "concurrency": 1, "validators": [],
                }],
                "validators": [{
                    "id": "v", "type": "quality", "phase": "post_execute",
                    "scope": "task", "severity_cap": None, "tools": [],
                    "check_tool_access": False, "criteria": [], "modes": [],
                }],
                "execution": {},
            })
            text = _text(pilot)
            assert _values(text, "tools") == ["none", "none"]
            assert "none" in _values(text, "validators")
            assert _values(text, "criteria") == ["none"]
            assert _values(text, "modes") == ["none"]
            assert _values(text, "check_tool_access") == ["no"]
            assert _values(text, "severity_cap") == ["—"]
    asyncio.run(run())


def test_protocol_view_renders_error_dictionary_only():
    async def run():
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(ProtocolView)
            view.update_data(_snapshot())
            view.update_data({"error": "Protocol file is invalid."})
            text = _text(pilot)
            assert text == "Protocol file is invalid."
            assert "\n" not in text
            for heading in ("Modes", "Validators", "Execution"):
                assert heading not in text
            assert "demo-protocol" not in text
    asyncio.run(run())


def test_protocol_view_plain_text_update_shows_message():
    async def run():
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(ProtocolView)
            view.update("Loading protocol…")
            assert _text(pilot) == "Loading protocol…"
            view.update("Protocol unavailable: timeout")
            assert _text(pilot) == "Protocol unavailable: timeout"
            view.update_data(_snapshot())
            assert "Demo Protocol" in _text(pilot)
    asyncio.run(run())


def test_protocol_view_new_dictionary_replaces_old_content():
    async def run():
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(ProtocolView)
            view.update_data(_snapshot())
            assert "Demo Protocol" in _text(pilot)
            assert "security" in _text(pilot)
            view.update_data({
                "protocol": {
                    "id": "new-protocol",
                    "name": "New Protocol",
                    "version": "9.0",
                    "initial_mode": "strict",
                    "effective_delivery": "push_branch",
                    "disagreement_policy": "unanimous",
                },
                "modes": [{
                    "id": "strict", "name": "Strict Mode",
                    "tools": ["read"], "concurrency": 1,
                    "validators": ["lint"],
                }],
                "validators": [{
                    "id": "lint", "type": "quality", "phase": "post_execute",
                    "scope": "task", "severity_cap": "warn",
                    "tools": ["read_file"], "check_tool_access": True,
                    "criteria": ["New criterion"], "modes": ["strict"],
                }],
                "execution": {
                    "max_retries": 1, "branch_ttl_days": 2,
                    "max_recovery_depth": 0, "max_total_fix_attempts": 4,
                    "branch_prefix": "new", "delivery": "push_branch",
                    "auto_merge": True, "parallel_runs": 5,
                    "non_blocking": True,
                },
            })
            text = _text(pilot)
            assert "New Protocol" in text and "new-protocol" in text
            assert "Strict Mode" in text and "New criterion" in text
            assert "push_branch" in text and "unanimous" in text
            for old in ("Demo Protocol", "demo-protocol", "Producer Mode",
                        "security", "local_merge", "majority"):
                assert old not in text
    asyncio.run(run())


def test_protocol_view_renders_bracketed_values_literally():
    async def run():
        async with _Host().run_test() as pilot:
            view = pilot.app.query_one(ProtocolView)
            view.update_data({
                "protocol": {
                    "id": "bracket-protocol",
                    "name": "[bold]Demo[/bold] [red]Protocol[/red]",
                    "version": "[1.0]",
                    "initial_mode": "producer",
                    "effective_delivery": "local_merge",
                    "disagreement_policy": "majority",
                },
                "modes": [{
                    "id": "producer", "name": "Mode [x]",
                    "tools": ["[read]"], "concurrency": 1, "validators": [],
                }],
                "validators": [{
                    "id": "spec", "type": "quality", "phase": "pre_execute",
                    "scope": "task", "severity_cap": None,
                    "tools": ["[tool]"], "check_tool_access": False,
                    "criteria": ["Keep [/italic] literal [link]text[/link]"],
                    "modes": ["producer"],
                }],
                "execution": {},
            })
            text = _text(pilot)
            assert "[bold]Demo[/bold] [red]Protocol[/red]" in text
            assert "[1.0]" in text
            assert "Mode [x]" in text
            assert "[read]" in text
            assert "[tool]" in text
            assert "Keep [/italic] literal [link]text[/link]" in text
            view.update("Loading [bold]now[/bold]")
            assert _text(pilot) == "Loading [bold]now[/bold]"
    asyncio.run(run())


def test_protocol_view_long_criteria_and_lists_stay_readable():
    async def run():
        long_criterion = (
            "A long criterion that keeps going with detail after detail: "
            + " ".join(f"clause-{index}" for index in range(80))
        )
        second_criterion = "A second long criterion " + ("word " * 120).strip()
        long_tools = [f"tool-{index}" for index in range(40)]
        async with _Host().run_test(size=(80, 20)) as pilot:
            view = pilot.app.query_one(ProtocolView)
            view.update_data({
                "protocol": {"id": "long", "name": "Long"},
                "modes": [{
                    "id": "m", "name": "M", "tools": long_tools,
                    "concurrency": 1, "validators": ["v"],
                }],
                "validators": [{
                    "id": "v", "type": "quality", "phase": "pre_execute",
                    "scope": "task", "severity_cap": "warn",
                    "tools": long_tools, "check_tool_access": True,
                    "criteria": [long_criterion, second_criterion],
                    "modes": ["m"],
                }],
                "execution": {},
            })
            await pilot.pause()
            text = _text(pilot)
            assert long_criterion in text
            assert second_criterion in text
            assert f"      - {long_criterion}" in text
            assert f"      - {second_criterion}" in text
            assert "tool-0" in text and "tool-39" in text
            assert "…" not in text
            assert view.max_scroll_y > 0
    asyncio.run(run())
