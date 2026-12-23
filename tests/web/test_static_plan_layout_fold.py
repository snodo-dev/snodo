"""Exercise folding of completed waves in the standalone plan layout."""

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
    console.log(JSON.stringify(window.snodoPlan.layout.build(JSON.parse(process.argv[2]),
      {width: 1, height: 1})));
    """
    result = subprocess.run(
        [NODE, "-e", harness, SCRIPT.read_text(), json.dumps(detail)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def detail():
    return {
        "waves": [{"id": 1, "tasks": ["a", "b"]}, {"id": 2, "tasks": ["c"]}],
        "tasks": {
            "a": {"status": "completed", "runs": [
                {"started_at": 1, "completed_at": 10, "source": "attempt"},
                {"started_at": 20, "completed_at": 442, "source": "current"},
            ]},
            "b": {"status": "completed"},
            "c": {"status": "running"},
        },
        "events": [
            {"type": "dispatch", "task": task, "coder": "coder"}
            for task in ("a", "b", "c")
        ] + [{"type": "validate", "task": "a", "validators": [f"v{i}" for i in range(8)]}],
    }


@pytest.mark.parametrize("status", ["running", "in_progress"])
def test_folded_wave_chips_and_edges(status):
    data = detail()
    data["tasks"]["c"]["status"] = status
    layout = build(data)
    chips = [node for node in layout["nodes"] if node["kind"] == "chip"]
    assert [(n["taskId"], n["wave"], n["label"]) for n in chips] == [
        ("a", 1, "a · 7m 2s · ×2"), ("b", 1, "b")
    ]
    assert all(n["w"] == pytest.approx(max(90, min(210, len(n["label"]) * 6.2 + 24))) for n in chips)
    assert not any(n.get("taskId") in {"a", "b"} and n["kind"] in {"task", "agent", "merge"} for n in layout["nodes"])
    assert {n["kind"] for n in layout["nodes"] if n.get("taskId") == "c"} == {"task", "agent", "merge"}
    for chip in chips:
        assert any(e["from"] == "wave-0" and e["to"] == chip["id"] and e["kind"] == "flow" for e in layout["edges"])
        assert any(e["from"] == chip["id"] and e["to"] == "wave-1" and e["kind"] == "flow" for e in layout["edges"])


def test_no_running_task_keeps_full_layout():
    data = detail()
    data["tasks"]["c"]["status"] = "completed"
    layout = build(data)
    assert not any(n["kind"] == "chip" for n in layout["nodes"])
    assert {n["taskId"] for n in layout["nodes"] if n["kind"] == "task"} == {"a", "b", "c"}
    assert {n["taskId"] for n in layout["nodes"] if n["kind"] == "agent"} == {"a", "b", "c"}


def test_mixed_and_empty_waves_remain_full():
    data = detail()
    data["tasks"]["b"]["status"] = "pending"
    data["waves"].insert(1, {"id": "empty", "tasks": []})
    nodes = build(data)["nodes"]
    assert not any(n["kind"] == "chip" for n in nodes)
    assert {n["taskId"] for n in nodes if n["kind"] == "task"} == {"a", "b", "c"}
    assert any(n["kind"] == "noop" for n in nodes)


def test_folded_geometry_and_integration_edge():
    data = detail()
    unfolded = copy.deepcopy(data)
    unfolded["tasks"]["c"]["status"] = "pending"
    folded_layout = build(data)
    full_layout = build(unfolded)
    def node(layout, ident):
        return next(n for n in layout["nodes"] if n["id"] == ident)

    assert node(folded_layout, "wave-1")["x"] < node(full_layout, "wave-1")["x"]
    assert node(folded_layout, "main")["y"] < node(full_layout, "main")["y"]
    data["waves"].reverse()
    layout = build(data)
    for chip in (n for n in layout["nodes"] if n["kind"] == "chip"):
        assert any(e["from"] == chip["id"] and e["to"] == "integration" and e["kind"] == "flow" for e in layout["edges"])


def test_incomplete_latest_run_omits_duration_but_keeps_attempts():
    data = detail()
    data["tasks"]["a"]["runs"][-1]["completed_at"] = None
    chip = next(n for n in build(data)["nodes"] if n.get("taskId") == "a")
    assert chip["label"] == "a · ×2"
