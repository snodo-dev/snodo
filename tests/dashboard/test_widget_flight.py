"""Pilot tests for stable in-flight plan rows."""

import asyncio

import pytest

from textual.app import App, ComposeResult

from snodo.dashboard.widgets.flight import FlightTree


class _Host(App):
    def compose(self) -> ComposeResult:
        yield FlightTree(id="flight")


def _plan(tasks):
    return {"name": "build", "queue": "nightly", "elapsed_seconds": 12,
            "segments": [{"status": task["status"]} for task in tasks], "tasks": tasks}


def _task(task_id, status="running"):
    return {"id": task_id, "wave": 1, "status": status, "phase": "coding",
            "elapsed_seconds": 9, "note": None, "validators": []}


def test_flight_updates_add_remove_selection_and_filter():
    async def run():
        app = _Host()
        async with app.run_test() as pilot:
            await pilot.pause()
            tree = app.query_one(FlightTree)
            tree.update([_plan([_task("alpha"), _task("beta")])])
            assert tree.row_count == 3
            tree.move_cursor(row=1, animate=False)
            selected_key = tree._row_locations.get_key(tree.cursor_row)
            tree.update([_plan([_task("alpha"), _task("gamma")])])
            assert tree.row_count == 3
            assert tree._row_locations.get_key(tree.cursor_row) == selected_key
            assert "task:build:beta" not in tree._row_keys
            assert "task:build:gamma" in tree._row_keys
            tree.filter("gamma")
            assert tree.row_count == 1
            assert "task:build:gamma" in tree._row_keys
            assert "task:build:alpha" not in tree._row_keys

    asyncio.run(run())


def test_segment_bar_renders_status_glyphs_with_theme_colors():
    from snodo.dashboard.theme import DARK_THEME, LIGHT_THEME
    from snodo.dashboard.widgets.flight import _bar

    statuses = ["completed", "running", "failed", "blocked", "errored", "pending"]
    segments = [{"status": status} for status in statuses]
    for theme_name in (DARK_THEME, LIGHT_THEME):
        app = _Host()
        from snodo.dashboard.theme import register_themes
        register_themes(app)
        app.theme = theme_name
        theme = app.current_theme
        rendered = _bar(segments, theme)
        assert rendered.plain == "■▶✗✗✗□"
        expected = [theme.success, theme.warning, theme.error, theme.error, theme.error,
                    theme.variables["text-muted"]]
        assert [rendered.spans[index].style for index in range(6)] == expected


def test_segment_bar_caps_many_tasks_and_keeps_proportional_statuses():
    from snodo.dashboard.widgets.flight import _MAX_SEGMENTS, _bar

    segments = [{"status": "completed"} for _ in range(80)]
    segments[40] = {"status": "failed"}
    rendered = _bar(segments)
    assert len(rendered.plain) == _MAX_SEGMENTS
    assert "✗" in rendered.plain


def test_refresh_preserves_selected_row_when_rows_are_added():
    async def run():
        app = _Host()
        async with app.run_test():
            tree = app.query_one(FlightTree)
            tree.update([_plan([_task("alpha"), _task("beta")])])
            tree.move_cursor(row=2, animate=False)
            selected_key = tree._row_locations.get_key(tree.cursor_row)
            tree.update([_plan([_task("alpha"), _task("beta"), _task("gamma")])])
            assert tree._row_locations.get_key(tree.cursor_row) == selected_key

    asyncio.run(run())


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "0:00"),
        (42, "0:42"),
        (312, "5:12"),
        (3599, "59:59"),
        (3600, "1:00:00"),
        (11109, "3:05:09"),
        (3_744_012, "1040:00:12"),
        (None, "—"),
        (-1, "0:00"),
    ],
)
def test_elapsed_formats_seconds_as_clock_time(seconds, expected):
    from snodo.dashboard.widgets.flight import _elapsed

    assert _elapsed(seconds) == expected


@pytest.mark.parametrize(
    ("phase", "note", "expected_detail", "expected_fact"),
    [
        ("unknown", None, "wave 1", "—"),
        ("CoDiNg", None, "wave 1  CoDiNg", "CoDiNg"),
        ("unknown", "waiting for input", "wave 1  waiting for input", "—"),
        ("", None, "wave 1", "—"),
        ("UNKNOWN", None, "wave 1", "—"),
    ],
)
def test_flight_hides_unknown_or_empty_phases_but_preserves_details(
    phase, note, expected_detail, expected_fact
):
    async def run():
        app = _Host()
        async with app.run_test():
            tree = app.query_one(FlightTree)
            task = _task("alpha")
            task.update(phase=phase, note=note)
            tree.update([_plan([task])])
            row = tree.get_row(tree._row_keys["task:build:alpha"])
            facts = tree._task_ids["task:build:alpha"][2]
            assert row[3] == expected_detail
            assert facts["phase"] == expected_fact

    asyncio.run(run())
