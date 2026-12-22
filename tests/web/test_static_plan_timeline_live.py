"""Exercise the derived live timeline projection without a browser."""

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
    console.log(JSON.stringify(result));
    """
    result = subprocess.run(
        [NODE, "-e", harness, SCRIPT.read_text(), json.dumps(detail)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def test_running_plan_active_agents():
    detail = {
        "tasks": {
            "coding": {"status": "in_progress"}, "unnamed": {"status": "running"},
            "validating": {"status": "running"}, "merged": {"status": "running"},
            "pending": {"status": "pending"}, "done": {"status": "done"},
            "failed": {"status": "failed"}, "no_dispatch": {"status": "running"},
        },
        "validators": {"lint": "tool", "test": "tool", "review": "agent"},
        "events": [
            {"type": "dispatch", "task": "coding", "coder": "alice"},
            {"type": "dispatch", "task": "unnamed"},
            {"type": "dispatch", "task": "validating", "coder": "bob"},
            {"type": "validate", "task": "validating", "validators": ["lint"]},
            {"type": "validate", "task": "validating", "validators": ["test", "lint"]},
            {"type": "dispatch", "task": "merged"},
            {"type": "task_merged", "task": "merged"},
            *[{"type": "dispatch", "task": task} for task in ("pending", "done", "failed")],
        ],
    }
    result = build(detail)
    assert result["state"] == "running"
    assert result["rail"] is not None
    assert result["live"] == {"running": True, "active": [
        {"task": "coding", "role": "coder", "name": "alice"},
        {"task": "unnamed", "role": "coder", "name": None},
        {"task": "validating", "role": "validator", "name": "review"},
    ]}


def test_finished_plan_has_no_active_agents():
    result = build({"tasks": {"a": {"status": "done"}}, "events": [
        {"type": "dispatch", "task": "a", "coder": "alice"},
        {"type": "task_merged", "task": "a"},
    ]})
    assert result["state"] == "done"
    assert result["live"] == {"running": False, "active": []}


def test_no_events():
    result = build({"tasks": {"a": {"status": "running"}}})
    assert result["state"] == "pending"
    assert result["live"] == {"running": False, "active": []}
