"""Exercise running and waiting agents in the standalone plan layout."""

import copy
import json
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-layout.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


def build(detail):
    harness = """
    global.window = {};
    eval(process.argv[1]);
    console.log(JSON.stringify(window.snodoPlan.layout.build(JSON.parse(process.argv[2]))));
    """
    result = subprocess.run(
        [NODE, "-e", harness, SCRIPT.read_text(), json.dumps(detail)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def detail(status):
    return {
        "waves": [{"tasks": ["task-a"]}],
        "tasks": {"task-a": {"status": status}},
        "validators": {"lint": "quality", "security": "security"},
        "validator_models": {"task-a": {"lint": "provider/model"}},
        "events": [{"type": "dispatch", "task": "task-a", "coder": "alice"}],
    }


@pytest.mark.parametrize("status", ["running", "in_progress"])
def test_running_task_and_waiting_validators(status):
    layout = build(detail(status))
    task = next(n for n in layout["nodes"] if n["kind"] == "task")
    agents = [n for n in layout["nodes"] if n["kind"] == "agent"]
    merge = next(n for n in layout["nodes"] if n["kind"] == "merge")
    assert task["running"] is True
    assert all(n["running"] is True for n in agents)
    assert [(n["label"], n["role"]) for n in agents] == [
        ("alice", "coder"), ("lint", "validator"), ("security", "validator")
    ]
    assert "pending" not in agents[0]
    assert [(n["category"], n["pending"]) for n in agents[1:]] == [
        ("quality", True), ("security", True)
    ]
    assert agents[1]["model"] == "provider/model"
    for agent in agents:
        assert any(e["from"] == task["id"] and e["to"] == agent["id"] and e["kind"] == "spawn" for e in layout["edges"])
        assert any(e["from"] == agent["id"] and e["to"] == merge["id"] and e["kind"] == "merge" for e in layout["edges"])
    assert "running" not in merge and "pending" not in merge


def test_validated_agent_is_not_pending():
    data = detail("running")
    data["events"].append({"type": "validate", "task": "task-a", "validators": ["lint"]})
    agents = [n for n in build(data)["nodes"] if n["kind"] == "agent"]
    assert [n["label"] for n in agents] == ["alice", "lint", "security"]
    assert "pending" not in agents[1]
    assert agents[2]["pending"] is True


def test_completed_task_has_no_running_or_pending_fields():
    data = detail("completed")
    data["events"].append({"type": "validate", "task": "task-a", "validators": ["lint"]})
    nodes = build(data)["nodes"]
    assert all("running" not in n and "pending" not in n for n in nodes)
    assert [n["label"] for n in nodes if n["kind"] == "agent"] == ["alice", "lint"]


def test_non_running_statuses_do_not_change_layout():
    data = detail("completed")
    data["waves"][0]["tasks"].append("task-b")
    data["tasks"]["task-b"] = {"status": "queued"}
    without_statuses = copy.deepcopy(data)
    for task in without_statuses["tasks"].values():
        task.pop("status")
    assert build(data) == build(without_statuses)


def test_real_agents_take_priority_over_pending_limit():
    data = detail("running")
    data["validators"] = {f"v{i}": "quality" for i in range(10)}
    data["events"].insert(0, {"type": "validate", "task": "task-a", "validators": ["v9", "v9"]})
    agents = [n for n in build(data)["nodes"] if n["kind"] == "agent"]
    assert len(agents) == 8
    assert [n["label"] for n in agents] == ["alice", "v9", "v0", "v1", "v2", "v3", "v4", "v5"]
    assert "pending" not in agents[1]
    assert all(n["pending"] for n in agents[2:])
