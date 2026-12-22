"""Check the delivery edge and its clearance in the standalone layout."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-layout.js"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("with_links", [False, True])
@pytest.mark.parametrize("size", [{"width": 1, "height": 1}, {"width": 3000, "height": 2000}])
def test_main_below_integration(with_links, size):
    detail = {
        "name": "plan",
        "integration": {"branch": "integration/" + "long-name-" * 4},
        "waves": [{"tasks": ["one", "two"]}],
        "events": [{"type": "dispatch", "task": "one", "coder": "agent"}],
    }
    if with_links:
        detail["links"] = {
            "upstream": [{"message_id": f"message-{i}"} for i in range(20)],
        }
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
    layout = json.loads(result.stdout)
    nodes = layout["nodes"]
    integration = next(node for node in nodes if node["id"] == "integration")
    main = next(node for node in nodes if node["id"] == "main")
    assert main["x"] == integration["x"]
    # The timeline strip reserves 90 below the 45 that main keeps from the old bottom.
    assert main["y"] == layout["height"] - 135
    assert all(main["y"] > node["y"] for node in nodes if node is not main)
    assert integration["x"] + integration["w"] / 2 <= layout["width"]
    assert any(edge["from"] == "integration" and edge["to"] == "main" and edge["kind"] == "merge"
               for edge in layout["edges"])
    for node in nodes:
        if node is main or node is integration or not integration["y"] < node["y"] < main["y"]:
            continue
        assert abs(node["x"] - integration["x"]) > node.get("w", 0) / 2
