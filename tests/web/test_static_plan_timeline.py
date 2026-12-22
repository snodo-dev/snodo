"""Exercise the replay timeline without a browser or network."""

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
    global.window = {snodoPlan: {existing: true}};
    eval(process.argv[1]);
    const detail = JSON.parse(process.argv[2]);
    const before = JSON.stringify(detail);
    const result = window.snodoPlan.timeline.build(detail);
    if (JSON.stringify(detail) !== before || !window.snodoPlan.existing) throw Error('mutation');
    console.log(JSON.stringify(result));
    """
    result = subprocess.run(
        [NODE, "-e", harness, SCRIPT.read_text(), json.dumps(detail)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def test_finished_plan():
    detail = {
        "waves": [{"id": "w1", "tasks": ["a"]}, {"id": "w2", "tasks": ["b"]}],
        "tasks": {
            "a": {"status": "done", "wave": "w1", "runs": [{"started_at": 100, "completed_at": 110}]},
            "b": {"status": "done", "wave": "w2", "runs": [{"started_at": 110, "completed_at": 120}]},
        },
        "events": [
            {"t": 100, "task": "a", "type": "dispatch", "coder": "alice"},
            {"t": 105, "task": "a", "type": "validate", "validators": ["test", "lint"], "outcome": "pass"},
            {"t": 110, "task": "a", "type": "task_merged", "merge_sha": "abc", "branch": "plan"},
            {"t": 110, "task": "b", "type": "dispatch"},
            {"t": 119, "task": "b", "type": "validate", "validators": ["test"]},
            {"t": 120, "task": "b", "type": "task_merged", "merge_sha": "def", "branch": "plan"},
        ],
    }
    result = build(detail)
    assert (result["duration"], result["introEnd"], result["state"]) == (20000, 2500, "done")
    assert result["tasks"]["a"]["start"] == 2500
    assert result["tasks"]["b"]["end"] == 20000
    assert result["waves"][0]["end"] == result["waves"][1]["start"]
    assert result["rail"] == {"at": 20000, "sha": "def", "branch": "plan"}
    assert result["tasks"]["b"]["mergeAt"] == 20000
    agents = result["tasks"]["a"]["agents"]
    assert [(a["role"], a["name"]) for a in agents] == [
        ("coder", "alice"), ("validator", "test"), ("validator", "lint")
    ]
    assert agents[1]["outcome"] == "pass"
    assert all(a["end"] - a["start"] >= 300 for a in agents)


def test_pending_plan():
    result = build({"waves": [{"id": "w", "tasks": ["a"]}], "tasks": {"a": {"status": "pending"}}})
    assert result["state"] == "pending"
    assert result["waves"] == [{"id": "w", "start": None, "end": None}]
    assert result["tasks"]["a"] == {"start": None, "end": None, "mergeAt": None, "outcome": "pending", "agents": []}
    assert result["rail"] is None


def test_blocked_and_partial_data():
    result = build({
        "waves": [{"id": "w", "tasks": ["a", "b"]}],
        "tasks": {"a": {"status": "blocked", "runs": [{"started_at": 10, "completed_at": 9}]},
                  "b": {"status": "pending"}},
        "events": [{"task": "a", "type": "dispatch"},
                   {"task": "a", "type": "validate", "t": 8, "validators": ["v", "v"], "outcome": "block"}],
    })
    assert result["state"] == "running"
    assert result["rail"] is None
    assert result["tasks"]["a"]["mergeAt"] is None
    assert result["tasks"]["a"]["end"] - result["tasks"]["a"]["start"] >= 300
    assert len(result["tasks"]["a"]["agents"]) == 2
    assert result["tasks"]["a"]["agents"][1]["outcome"] == "block"
    assert build(None)["state"] == "pending"
    assert build({"waves": [None], "tasks": {"a": None}, "events": [None]})["rail"] is None


def test_long_run_is_compressed_without_losing_order():
    detail = {
        "waves": [{"id": "w", "tasks": ["long", "short", "later"]}],
        "tasks": {
            "long": {"status": "done", "runs": [{"started_at": 0, "completed_at": 2400}]},
            "short": {"status": "done", "runs": [{"started_at": 0, "completed_at": 120}]},
            "later": {"status": "done", "runs": [{"started_at": 120, "completed_at": 240}]},
        },
        "events": [
            {"t": 0, "task": "long", "type": "dispatch", "coder": "long"},
            {"t": 0, "task": "short", "type": "dispatch", "coder": "short"},
            {"t": 120, "task": "short", "type": "task_merged"},
            {"t": 120, "task": "later", "type": "dispatch", "coder": "later"},
            {"t": 240, "task": "later", "type": "task_merged"},
            {"t": 2400, "task": "long", "type": "task_merged"},
            {"t": 2520, "type": "task_merged"},
        ],
    }
    result = build(detail)
    tasks = result["tasks"]
    long, short, later = (tasks[name] for name in ("long", "short", "later"))
    assert long["start"] == short["start"] == result["introEnd"]
    assert short["end"] == short["mergeAt"] == later["start"]
    assert short["mergeAt"] < later["mergeAt"] < long["mergeAt"] < result["rail"]["at"]
    assert result["rail"]["at"] == result["duration"]
    assert result["waves"][0]["start"] == long["start"]
    assert result["waves"][0]["end"] == long["end"]
    bars = list(tasks.values()) + [agent for task in tasks.values() for agent in task["agents"]]
    assert all(result["introEnd"] <= bar["start"] <= bar["end"] <= result["duration"] for bar in bars)
    length = lambda bar: bar["end"] - bar["start"]  # noqa: E731
    assert length(long) > max(length(short), length(later))
    assert length(long["agents"][0]) > max(length(short["agents"][0]), length(later["agents"][0]))
    assert length(long) / (result["duration"] - result["introEnd"]) < 2400 / 2520


@pytest.mark.parametrize("detail", [
    {},
    {"tasks": {"a": {"runs": [{"started_at": 100}]}}},
    {"tasks": {"a": {"runs": [{"started_at": 100, "completed_at": 100}]}},
     "events": [{"t": 100, "task": "a", "type": "dispatch"},
                {"t": 100, "task": "a", "type": "task_merged"}]},
])
def test_degenerate_times(detail):
    result = build(detail)
    assert result["duration"] == 20000
    assert result["introEnd"] == 2500
    for task in result["tasks"].values():
        for bar in [task, *task["agents"]]:
            if bar["start"] is not None:
                assert result["introEnd"] <= bar["start"] <= bar["end"] <= result["duration"]
    if result["rail"] is not None:
        assert result["introEnd"] <= result["rail"]["at"] <= result["duration"]
