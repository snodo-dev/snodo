"""Exercise Plans from on-disk plan files through the live dashboard path."""

import asyncio
import json

from snodo.dashboard.now_app import NowApp
from snodo.dashboard.plan_intent import PlanIntentScreen
from snodo.dashboard.snapshot import build_snapshot
from snodo.dashboard.widgets.summary import PlansTable


def _write_plan(root, name, intent):
    plan_dir = root / ".snodo" / "plans" / name
    plan_dir.mkdir(parents=True)
    (plan_dir / "plan.yml").write_text(
        f"intent: |\n  {intent}\nwaves:\n"
        "  - id: wave-1\n    tasks: [task-a]\n"
        "  - id: wave-2\n    tasks: [task-b]\n",
        encoding="utf-8",
    )
    (plan_dir / "status.json").write_text(
        json.dumps({"tasks": {"task-a": "pending", "task-b": "pending"}}),
        encoding="utf-8",
    )


def test_plans_live_path_keyboard_and_refresh(tmp_path):
    async def run():
        _write_plan(tmp_path, "alpha", "Alpha plan intent from disk.")
        _write_plan(tmp_path, "beta", "Beta plan intent from disk.")
        snapshot = build_snapshot(tmp_path)
        assert [plan["name"] for plan in snapshot["plans"]] == ["alpha", "beta"]
        assert snapshot["plans"][0]["waves"]

        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("2")
            await pilot.pause()
            table = app.query_one("#plans-table", PlansTable)
            assert table.has_focus
            assert "+ alpha" in str(table.get_row_at(0)[0])
            assert "+ beta" in str(table.get_row_at(1)[0])

            await pilot.press("down", "enter")
            await pilot.pause()
            assert any("Wave wave-1" in str(table.get_row_at(i)[0]) for i in range(table.row_count))
            await pilot.press("down", "enter")
            await pilot.pause()
            assert any("task-a" in str(table.get_row_at(i)[0]) for i in range(table.row_count))

            selected = table.selected_key()
            await pilot.press("o")
            await pilot.pause()
            assert isinstance(app.screen, PlanIntentScreen)
            assert app.screen.plan["intent"].strip() == "Beta plan intent from disk."
            assert app.screen.query_one("#plan-intent-markdown") is not None
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen is app.screen_stack[0]
            assert table.selected_key() == selected

            await pilot.pause(2.2)
            assert any("task-a" in str(table.get_row_at(i)[0]) for i in range(table.row_count))
            assert table.selected_key() == selected

    asyncio.run(run())
