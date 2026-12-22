"""Exercise the standalone plan layout without a browser."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-layout.js"
NODE = shutil.which("node")


def build(detail, size=None):
    harness = """
    global.window = {};
    eval(process.argv[1]);
    console.log(JSON.stringify(window.snodoPlan.layout.build(
      JSON.parse(process.argv[2]), JSON.parse(process.argv[3]))));
    """
    result = subprocess.run(
        [NODE, "-e", harness, SCRIPT.read_text(), json.dumps(detail), json.dumps(size)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def assert_valid(layout):
    nodes = layout["nodes"]
    ids = {node["id"] for node in nodes}
    assert len(ids) == len(nodes)
    assert all(edge["from"] in ids and edge["to"] in ids for edge in layout["edges"])
    assert {"intent", "plan", "main"} <= {node["kind"] for node in nodes}
    positions = [(n["x"], n["y"]) for n in nodes if n["kind"] == "task"]
    assert len(positions) == len(set(positions))


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_layout_graph():
    detail = {
        "name": "chosen", "intent_text": "x" * 80,
        "siblings": {"siblings": [{"name": "other"}]},
        "waves": [{"id": 1, "tasks": ["a", "b"]}, {"id": 2, "tasks": ["c"]}],
        "events": [
            {"type": "dispatch", "task": "a", "coder": "coder"},
            {"type": "validate", "task": "a", "validators": ["v1", "v1", "v2"]},
        ],
    }
    layout = build(detail)
    assert_valid(layout)
    assert layout["width"] >= 1100 and layout["height"] >= 720
    plans = [n for n in layout["nodes"] if n["kind"] == "plan"]
    assert next(n for n in plans if n["selected"])["clickable"] is False
    assert next(n for n in plans if not n["selected"])["clickable"] is True
    agents = [n for n in layout["nodes"] if n["kind"] == "agent"]
    assert [(n["label"], n["role"]) for n in agents] == [
        ("coder", "coder"), ("v1", "validator"), ("v2", "validator")
    ]
    assert len([n for n in layout["nodes"] if n["kind"] == "merge"]) == 3
    assert next(n for n in layout["nodes"] if n["kind"] == "intent")["label"].endswith("…")
    larger = build(detail, {"width": 3000, "height": 2000})
    assert (larger["width"], larger["height"]) == (3000, 2000)


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("detail", [
    {"name": "empty", "waves": []},
    {"name": "no siblings", "waves": [{"id": 1, "tasks": ["a"]}]},
    {"name": "no events", "events": [], "waves": [{"id": 1, "tasks": ["a"]}]},
    None,
])
def test_partial_layout(detail):
    assert_valid(build(detail))


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_content_spacing():
    tasks = ["task-" + str(i) + "x" * (i * 5) for i in range(4)]
    detail = {
        "name": "chosen " * 15, "intent_text": "intent " * 20,
        "siblings": {"siblings": [{"name": "sibling " * 15 + str(i)} for i in range(5)]},
        "waves": [{"tasks": tasks}, {"tasks": ["next"]}],
        "events": [event for task in tasks for event in (
            {"type": "validate", "task": task, "validators": ["validator-" + str(i) for i in range(6)]},
            {"type": "dispatch", "task": task, "coder": "coder"},
        )],
    }
    layout = build(detail, {"width": 1, "height": 1})
    assert_valid(layout)
    boxes = [n for n in layout["nodes"] if n["kind"] in {"intent", "plan", "wave", "task", "integration"}]
    for i, a in enumerate(boxes):
        assert a["w"] == pytest.approx(max(90, min(210, len(a["label"]) * 6.2 + 24)))
        assert "title" in a
        for b in boxes[i + 1:]:
            assert abs(a["x"] - b["x"]) >= (a["w"] + b["w"]) / 2 or abs(a["y"] - b["y"]) >= 34
    assert next(n for n in boxes if n["kind"] == "intent")["title"] == detail["intent_text"]
    rows = []
    for task in tasks:
        agents = [n for n in layout["nodes"] if n["kind"] == "agent" and n["taskId"] == task]
        assert len(agents) == 7 and agents[0]["role"] == "coder"
        assert all(b["y"] - a["y"] >= 22 for a, b in zip(agents, agents[1:]))
        rows.append((agents[0]["y"] - 12, agents[-1]["y"] + 12))
    assert all(a[1] <= b[0] for a, b in zip(rows, rows[1:]))
    task_boxes = [n for n in boxes if n["kind"] == "task" and n["taskId"] in tasks]
    assert max(n["x"] - n["w"] / 2 for n in task_boxes) == pytest.approx(
        min(n["x"] - n["w"] / 2 for n in task_boxes))
    assert layout["height"] >= rows[-1][1]
    assert layout["width"] > 1100


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("validators", [None, {"validator-long-name-" + "x" * 30: "security"}])
def test_stage_metadata_and_validator_categories(validators):
    validator = "validator-long-name-" + "x" * 30
    detail = {
        "name": "chosen", "siblings": {"siblings": [{"name": "other"}]},
        "waves": [{"id": "wave-a", "tasks": ["task-a"]}, {"tasks": ["task-b"]}],
        "events": [
            {"type": "dispatch", "task": "task-a", "coder": "coder"},
            {"type": "validate", "task": "task-a", "validators": [validator, "missing"]},
        ],
    }
    if validators is not None:
        detail["validators"] = validators
    nodes = build(detail)["nodes"]
    for node in nodes:
        kind = node["kind"]
        if kind == "plan" and node["selected"]:
            assert node["stage"] == {"kind": "plan", "ref": "chosen"}
        elif kind == "plan":
            assert node["clickable"] is True
            assert "stage" not in node
        elif kind == "wave":
            assert node["stage"] == {"kind": "wave", "ref": node["wave"]}
        elif kind == "task":
            assert node["stage"] == {"kind": "task", "ref": node["taskId"]}
        elif kind == "agent":
            name = validator if node["label"].endswith("…") else node["label"]
            assert node["stage"] == {"kind": "agent", "ref": "task-a", "agent": name}
            if node["role"] == "validator":
                assert node["category"] == (validators or {}).get(name)
            else:
                assert "category" not in node
        else:
            assert "stage" not in node
