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
    assert (layout["width"], layout["height"]) == (1100, 720)
    plans = [n for n in layout["nodes"] if n["kind"] == "plan"]
    assert next(n for n in plans if n["selected"])["clickable"] is False
    assert next(n for n in plans if not n["selected"])["clickable"] is True
    agents = [n for n in layout["nodes"] if n["kind"] == "agent"]
    assert [(n["label"], n["role"]) for n in agents] == [
        ("coder", "coder"), ("v1", "validator"), ("v2", "validator")
    ]
    assert len([n for n in layout["nodes"] if n["kind"] == "merge"]) == 3
    assert next(n for n in layout["nodes"] if n["kind"] == "intent")["label"].endswith("…")
    assert build(detail, {"width": 800, "height": 600})["width"] == 800


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("detail", [
    {"name": "empty", "waves": []},
    {"name": "no siblings", "waves": [{"id": 1, "tasks": ["a"]}]},
    {"name": "no events", "events": [], "waves": [{"id": 1, "tasks": ["a"]}]},
    None,
])
def test_partial_layout(detail):
    assert_valid(build(detail))
