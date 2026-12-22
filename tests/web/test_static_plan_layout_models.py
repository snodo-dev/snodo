"""Exercise optional validator models in the standalone plan layout."""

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


DETAIL = {
    "waves": [{"tasks": ["first", "second"]}],
    "events": [
        {"type": "dispatch", "task": "first", "coder": "adr"},
        {"type": "validate", "task": "first", "validators": ["adr", "lint", "empty"]},
        {"type": "validate", "task": "second", "validators": ["adr"]},
    ],
    "validators": {"adr": "review", "lint": "static"},
}


def test_models_only_on_matching_validators_and_layout_unchanged():
    baseline, layout = build(DETAIL), build({**DETAIL, "validator_models": {"first": {"adr": "qwen4", "empty": ""}, "second": {"adr": "other"}}})
    agents = [node for node in layout["nodes"] if node["kind"] == "agent"]
    assert [(n["taskId"], n["label"], n["role"], n.get("model")) for n in agents] == [
        ("first", "adr", "coder", None), ("first", "adr", "validator", "qwen4"),
        ("first", "lint", "validator", None), ("first", "empty", "validator", None), ("second", "adr", "validator", "other"),
    ]
    assert all("model" not in n for n in agents if n.get("model") is None)
    for actual, expected in zip(layout["nodes"], baseline["nodes"], strict=True):
        for key in ("model", "suffix"):
            actual.pop(key, None)
        if actual["kind"] in {"merge", "integration", "main"}:
            actual["x"] = expected["x"]
    layout["width"], layout["strip"] = baseline["width"], baseline["strip"]
    assert layout == baseline


@pytest.mark.parametrize("models", [
    None, [], "bad", 42, {"first": None}, {"first": []}, {"first": "bad"},
    {"first": {"adr": None}}, {"first": {"adr": 42}},
    {"first": {"adr": {}}}, {"first": {"adr": []}},
])
def test_malformed_models_are_ignored(models):
    assert build({**DETAIL, "validator_models": models}) == build(DETAIL)
