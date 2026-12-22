"""Real clock timing in the replay timeline."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-timeline.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


def build(detail):
    harness = """
    global.window = {};
    eval(process.argv[1]);
    const detail = JSON.parse(process.argv[2]);
    const before = JSON.stringify(detail);
    const result = window.snodoPlan.timeline.build(detail);
    if (JSON.stringify(detail) !== before) throw Error('mutation');
    console.log(JSON.stringify(result.timing));
    """
    result = subprocess.run(
        [NODE, "-e", harness, SCRIPT.read_text(), json.dumps(detail)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def test_finished_timing():
    assert build({
        "waves": [{"id": "one", "tasks": ["a"]}, {"id": "two", "tasks": ["b"]}],
        "tasks": {
            "a": {"status": "done", "runs": [{"started_at": 110, "completed_at": 120}]},
            "b": {"status": "done", "wave": "two", "runs": [{"started_at": 125, "completed_at": 145}]},
        },
        "events": [
            {"type": "plan_run", "t": 90}, {"type": "plan_run", "t": 100},
            {"type": "dispatch", "task": "a", "t": 110},
            {"type": "task_merged", "task": "a", "t": 122},
            {"type": "task_merged", "task": "b", "t": 140},
            {"type": "validate", "t": 150},
        ],
    }) == {
        "start": 100, "end": 150, "mergedAt": 140, "seconds": 50, "running": False,
        "waves": [{"id": "one", "start": 110, "end": 122, "seconds": 12},
                  {"id": "two", "start": 125, "end": 145, "seconds": 20}],
    }


def test_running_timing():
    assert build({
        "waves": [{"id": "w", "tasks": ["a"]}],
        "tasks": {"a": {"status": "running", "runs": [{"started_at": 10}]}},
        "events": [{"type": "dispatch", "task": "a", "t": 11}],
    }) == {
        "start": 10, "end": None, "mergedAt": None, "seconds": None, "running": True,
        "waves": [{"id": "w", "start": 10, "end": 11, "seconds": 1}],
    }


def test_missing_timestamps_are_not_synthesized():
    assert build({
        "waves": [{"id": "w", "tasks": ["a"]}],
        "tasks": {"a": {"status": "pending"}},
        "events": [{"type": "plan_run"}, {"type": "dispatch", "task": "a"},
                   {"type": "task_merged", "task": "a"}],
    }) == {
        "start": None, "end": None, "mergedAt": None, "seconds": None, "running": True,
        "waves": [{"id": "w", "start": None, "end": None, "seconds": None}],
    }
