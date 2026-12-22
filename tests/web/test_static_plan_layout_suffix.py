"""Exercise validator suffixes in the standalone plan layout."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-layout.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
DETAIL = {
    "waves": [{"tasks": ["task"]}],
    "events": [
        {"type": "dispatch", "task": "task", "coder": "reviewer"},
        {"type": "validate", "task": "task", "validators": ["reviewer"]},
    ],
}


def build(**extra):
    harness = """
    global.window = {};
    eval(process.argv[1]);
    console.log(JSON.stringify(window.snodoPlan.layout.build(JSON.parse(process.argv[2]))));
    """
    result = subprocess.run(
        [NODE, "-e", harness, SCRIPT.read_text(), json.dumps({**DETAIL, **extra})],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def validator(layout):
    return next(n for n in layout["nodes"] if n.get("role") == "validator")


@pytest.mark.parametrize(("selection", "expected"), [
    ({"model": "qwen4", "decided_by": "jev", "probability": 0.85}, "jev:qwen4 (p 0.85)"),
    ({"model": "qwen4", "decided_by": "jev"}, "jev:qwen4"),
    ({"model": "openai/gpt-6.1-terra", "decided_by": "default", "probability": 0.85}, "gpt-6.1-terra"),
    ({"model": "qwen4", "decided_by": "jev", "probability": "0.85"}, "jev:qwen4"),
])
def test_selection_suffix(selection, expected):
    node = validator(build(validator_selection={"task": {"reviewer": selection}}))
    assert node["suffix"] == expected
    assert "model" not in node


def test_usage_model_takes_precedence_and_coder_has_no_suffix():
    layout = build(
        validator_models={"task": {"reviewer": "openai/gpt-6.1-terra"}},
        validator_selection={"task": {"reviewer": {"model": "qwen4", "decided_by": "jev", "probability": 0.85}}},
    )
    assert validator(layout)["suffix"] == "jev:gpt-6.1-terra (p 0.85)"
    assert validator(layout)["model"] == "openai/gpt-6.1-terra"
    assert all("suffix" not in n for n in layout["nodes"] if n.get("role") == "coder")


def test_usage_only_and_no_data():
    assert validator(build(validator_models={"task": {"reviewer": "provider/qwen4"}}))["suffix"] == "qwen4"
    assert "suffix" not in validator(build())


def test_long_suffix_moves_merge_right():
    baseline = build()
    layout = build(validator_models={"task": {"reviewer": "provider/a-very-long-model-name"}})
    def merge_x(graph):
        return next(n["x"] for n in graph["nodes"] if n["kind"] == "merge")
    assert merge_x(layout) > merge_x(baseline)


@pytest.mark.parametrize("bad", [None, [], "bad", 42, {"task": None}, {"task": []},
                                 {"task": "bad"}, {"task": {"reviewer": []}},
                                 {"task": {"reviewer": {"model": [], "decided_by": []}}}])
def test_malformed_maps_are_ignored(bad):
    assert "suffix" not in validator(build(validator_models=bad, validator_selection=bad))
