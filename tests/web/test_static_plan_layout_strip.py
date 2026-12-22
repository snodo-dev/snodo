"""Check the reserved timeline strip in the standalone plan layout."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-layout.js"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("detail,size,old_height", [
    ({}, None, 720),
    ({}, {"width": 3000, "height": 2000}, 2000),
    ({"links": {"upstream": [{"message_id": "one"}]}}, None, 870),
    ({"waves": [{"tasks": [str(i) for i in range(20)]}]},
     {"width": 1, "height": 1}, 1316),
])
def test_strip_geometry(detail, size, old_height):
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
    main = next(node for node in layout["nodes"] if node["id"] == "main")
    assert main["y"] == old_height - 45
    assert layout["height"] == old_height + 90
    assert layout["strip"] == {"y": main["y"] + 70, "x1": 20, "x2": layout["width"] - 20}
