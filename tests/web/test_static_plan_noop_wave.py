"""Check the standalone plan layout's empty-wave flow."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-layout.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


def layout_for(waves):
    harness = """
    global.window = {};
    eval(process.argv[1]);
    console.log(JSON.stringify(window.snodoPlan.layout.build(JSON.parse(process.argv[2]))));
    """
    result = subprocess.run(
        [NODE, "-e", harness, SCRIPT.read_text(), json.dumps({"waves": waves})],
        check=True, capture_output=True, text=True,
    )
    layout = json.loads(result.stdout)
    return {node["id"]: node for node in layout["nodes"]}, {
        (edge["from"], edge["to"], edge["kind"]) for edge in layout["edges"]
    }


def test_empty_wave_has_noop_between_waves():
    nodes, edges = layout_for([{"id": 1, "tasks": []}, {"id": 2, "tasks": ["a"]}])
    wave, noop, following = nodes["wave-0"], nodes["noop-0"], nodes["wave-1"]
    assert noop["kind"] == "noop"
    assert noop["label"] == "No-Op"
    assert noop["wave"] == 1
    assert "no tasks ran" in noop["title"].lower()
    assert noop["w"] == 74
    assert wave["y"] == noop["y"] == following["y"]
    assert wave["x"] + wave["w"] / 2 < noop["x"] - noop["w"] / 2
    assert following["x"] - following["w"] / 2 - (noop["x"] + noop["w"] / 2) >= 50
    assert ("wave-0", "noop-0", "flow") in edges
    assert ("noop-0", "wave-1", "flow") in edges
    assert ("wave-0", "wave-1", "flow") not in edges
    assert "noop-1" not in nodes


def test_last_empty_wave_connects_to_integration():
    nodes, edges = layout_for([{"id": 1, "tasks": ["a"]}, {"id": 2, "tasks": []}])
    assert nodes["noop-1"]["wave"] == 2
    assert ("wave-1", "noop-1", "flow") in edges
    assert ("noop-1", "integration", "flow") in edges
    assert ("wave-1", "integration", "flow") not in edges
    assert nodes["integration"]["x"] - nodes["integration"]["w"] / 2 - (
        nodes["noop-1"]["x"] + nodes["noop-1"]["w"] / 2
    ) >= 50


def test_populated_waves_have_no_noops():
    nodes, _ = layout_for([{"id": 1, "tasks": ["a"]}, {"id": 2, "tasks": ["b"]}])
    assert not any(node["kind"] == "noop" for node in nodes.values())


def test_consecutive_empty_waves_chain():
    _, edges = layout_for([{"id": 1, "tasks": []}, {"id": 2, "tasks": []}])
    assert ("noop-0", "wave-1", "flow") in edges
    assert ("wave-1", "noop-1", "flow") in edges
    assert ("noop-1", "integration", "flow") in edges
