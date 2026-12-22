"""Exercise cross-project link geometry in the standalone layout."""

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


def link_edges(layout):
    return {(edge["from"], edge["to"]) for edge in layout["edges"] if edge["kind"] == "link"}


def test_no_links():
    baseline = build({"name": "chosen"})
    assert build({"name": "chosen", "links": {"upstream": [], "downstream": []}}) == baseline
    assert not [node for node in baseline["nodes"] if node["kind"] == "link"]


def test_upstream_chain():
    entry = {"message_id": "m1", "sent_at": "today", "from_project": "alpha",
             "from_orchestrator": "orch", "plan": "local", "task": "t",
             "linked_plan": {"project": "alpha", "plan": "remote"}}
    layout = build({"links": {"upstream": [entry]}})
    nodes = {n["id"]: n for n in layout["nodes"]}
    message = nodes["link-upstream-message-0"]
    assert all(message[key] == value for key, value in entry.items())
    assert (message["kind"], message["role"], message["direction"]) == ("link", "message", "upstream")
    remote = nodes["link-upstream-plan-0"]
    assert (remote["role"], remote["direction"], remote["project"], remote["plan"], remote["label"]) == (
        "plan", "upstream", "alpha", "remote", "alpha / remote")
    assert link_edges(layout) == {(remote["id"], message["id"]), (message["id"], "plan")}


def test_downstream_chains_and_spacing():
    entries = [
        {"message_id": "first", "sent_at": "now", "to_project": "one", "task": "a",
         "plans": [{"project": "one", "plan": "a"}, {"project": "two", "plan": "b"}]},
        {"message_id": "second", "to_project": "three", "task": "b",
         "plans": [{"project": "three", "plan": "c"}]},
    ]
    layout = build({"links": {"downstream": entries}})
    nodes = [n for n in layout["nodes"] if n["kind"] == "link"]
    assert len(nodes) == 5
    for i, entry in enumerate(entries):
        message = next(n for n in nodes if n["id"] == f"link-downstream-message-{i}")
        assert message["role"] == "message" and message["direction"] == "downstream"
        assert all(message[key] == value for key, value in entry.items())
        assert ("plan", message["id"]) in link_edges(layout)
        for j, plan in enumerate(entry["plans"]):
            remote = next(n for n in nodes if n["id"] == f"link-downstream-plan-{i}-{j}")
            assert (remote["project"], remote["plan"]) == (plan["project"], plan["plan"])
            assert remote["role"] == "plan" and remote["direction"] == "downstream"
            assert (message["id"], remote["id"]) in link_edges(layout)
    assert all(a["x"] + a["w"] / 2 < b["x"] - b["w"] / 2 for a, b in zip(nodes, nodes[1:]))
    assert layout["width"] >= nodes[-1]["x"] + nodes[-1]["w"] / 2


@pytest.mark.parametrize("links", [None, [], "bad", {"upstream": {}, "downstream": None},
                                    {"upstream": [None, "bad", []], "downstream": [42]}])
def test_malformed_links(links):
    assert build({"links": links}) == build({})


def test_existing_geometry_unchanged():
    detail = {"name": "chosen", "waves": [{"tasks": ["a", "b"]}]}
    baseline = build(detail)
    linked = build({**detail, "links": {"upstream": [{"message_id": "x", "linked_plan": None}]}})
    # Main sits below the whole drawing, so it moves down when the link lane is added.
    assert [n for n in linked["nodes"][:len(baseline["nodes"])] if n["id"] != "main"] == [
        n for n in baseline["nodes"] if n["id"] != "main"]
    assert linked["edges"][:len(baseline["edges"])] == baseline["edges"]
    assert linked["height"] > baseline["height"]
    assert min(n["y"] for n in linked["nodes"] if n["kind"] == "link") > max(
        n["y"] for n in baseline["nodes"])
