"""Exercise recon nodes in the standalone plan layout."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-layout.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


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


def recon_item(recon_id, created_at, **extra):
    item = {
        "recon_id": recon_id,
        "created_at": created_at,
        "completed_at": created_at + 5,
        "status": "complete",
        "agent_count": 3,
        "succeeded_agents": 2,
        "failed_agents": 1,
        "inferred": True,
    }
    item.update(extra)
    return item


def test_no_recons_keeps_layout():
    detail = {"name": "chosen", "waves": [{"id": 1, "tasks": ["a"]}]}
    baseline = build(detail)
    assert build({**detail, "recons": []}) == baseline
    assert build({**detail, "recons": None}) == baseline
    assert build({**detail, "recons": "bad"}) == baseline
    assert build({**detail, "recons": [None, 4, "bad", {}]}) == baseline
    assert not [n for n in baseline["nodes"] if n["kind"] == "recon"]


def test_recon_nodes_ordered_and_chained():
    first = recon_item("rec_aaa", 20, status="running", succeeded_agents=1, failed_agents=0)
    second = recon_item("rec_bbb", 10, status="failed", succeeded_agents=0, failed_agents=3)
    third = recon_item("rec_ccc", 30)
    layout = build({"name": "chosen", "waves": [{"id": 1, "tasks": ["a"]}],
                    "recons": [first, third, second]})
    nodes = {n["id"]: n for n in layout["nodes"]}
    recons = [n for n in layout["nodes"] if n["kind"] == "recon"]
    assert [n["recon_id"] for n in recons] == ["rec_bbb", "rec_aaa", "rec_ccc"]
    assert [n["id"] for n in recons] == ["recon-0", "recon-1", "recon-2"]
    assert all(n["label"] == "recon" for n in recons)
    assert nodes["recon-0"]["status"] == "failed"
    assert nodes["recon-0"]["started_at"] == 10
    assert nodes["recon-0"]["completed_at"] == 15
    assert nodes["recon-0"]["failed_agents"] == 3
    flow = {(e["from"], e["to"]) for e in layout["edges"] if e["kind"] == "flow"}
    for left, right in [("intent", "recon-0"), ("recon-0", "recon-1"),
                        ("recon-1", "recon-2"), ("recon-2", "plan")]:
        assert (left, right) in flow
    assert ("intent", "plan") not in flow


def test_recon_title_and_label_carry_no_query():
    item = recon_item("rec_abc123", 100, query="secret search text")
    layout = build({"name": "chosen", "recons": [item]})
    node = next(n for n in layout["nodes"] if n["kind"] == "recon")
    assert node["label"] == "recon"
    assert node["title"] == "recon rec_abc123 · complete · 2 of 3 agents ok · inferred"
    assert "secret" not in json.dumps(layout)
    assert "query" not in node


def test_recon_cap_and_invalid_items():
    items = [recon_item("rec_" + str(i), i) for i in range(25)]
    invalid = [
        None, "text", 7, [],
        {}, {"recon_id": None}, {"recon_id": 12}, {"recon_id": ""},
    ]
    layout = build({"name": "chosen", "recons": invalid + items})
    recons = [n for n in layout["nodes"] if n["kind"] == "recon"]
    assert len(recons) == 20
    assert [n["recon_id"] for n in recons] == ["rec_" + str(i) for i in range(20)]


def test_recon_nodes_do_not_overlap_and_fit_canvas():
    detail = {
        "name": "chosen plan", "intent_text": "intent " * 12,
        "siblings": {"siblings": [{"name": "sibling " * 8 + str(i)} for i in range(4)]},
        "waves": [{"id": 1, "tasks": ["task-a", "task-b"]}],
        "events": [
            {"type": "dispatch", "task": "task-a", "coder": "coder-1"},
            {"type": "validate", "task": "task-a", "validators": ["v1", "v2"]},
        ],
        "integration": {"branch": "integration/" + "branch-" * 6},
        "links": {"upstream": [{"message_id": "m1"}]},
        "recons": [recon_item("rec_" + str(i), i) for i in range(20)],
    }
    layout = build(detail, {"width": 1, "height": 1})
    nodes = layout["nodes"]

    def box(node):
        if "w" in node:
            width = node["w"]
        elif node["kind"] in {"intent", "plan", "wave", "task", "chip", "noop", "integration"}:
            width = max(90, min(210, len(node["label"]) * 6.2 + 24))
        else:
            width = 18
        height = 34 if "w" in node or node["kind"] in {"intent", "plan", "wave", "task", "chip", "noop", "integration"} else 18
        return (node["x"] - width / 2, node["y"] - height / 2,
                node["x"] + width / 2, node["y"] + height / 2)

    recons = [n for n in nodes if n["kind"] == "recon"]
    assert len(recons) == 20
    for recon in recons:
        ax1, ay1, ax2, ay2 = box(recon)
        assert 0 <= ax1 and ax2 <= layout["width"]
        assert 0 <= ay1 and ay2 <= layout["height"]
        for other in nodes:
            if other is recon:
                continue
            bx1, by1, bx2, by2 = box(other)
            assert ax2 <= bx1 or bx2 <= ax1 or ay2 <= by1 or by2 <= ay1, (
                recon["id"], other["id"])
