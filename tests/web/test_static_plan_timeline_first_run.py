"""The real-time strip starts at the first available plan or task start."""

import pytest

from tests.web.test_static_plan_timeline_timing import build, pytestmark  # noqa: F401


@pytest.mark.parametrize(
    ("events", "starts", "expected"),
    [
        ([{"type": "plan_run", "t": 50}, {"type": "plan_run", "t": 120}], [60, 200], 50),
        ([], [60, 200], 60),
        ([{"type": "plan_run", "t": 120}], [60, 200], 60),
        ([{"type": "plan_run"}], [None, None], None),
        ([{"type": "plan_run", "t": "invalid"}, {"type": "plan_run", "t": 50}], [60], 50),
    ],
)
def test_first_run_start(events, starts, expected):
    tasks = {
        str(index): {"status": "done", "runs": [{"started_at": start}]}
        for index, start in enumerate(starts)
    }
    assert build({"events": events, "tasks": tasks})["start"] == expected
