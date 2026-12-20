"""Static tests for the Dispatch view and the retired Orchestrator view.

The Orchestrator view was retired from the dashboard shell; these tests
assert the retired assets and shell entries stay absent. The rendering case
is kept guarded so coverage is retained if the view is ever brought back.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from starlette.testclient import TestClient

from snodo.web.app import create_app


ROOT = Path(__file__).parents[2]
STATIC = ROOT / "snodo" / "web" / "static"
SHELL = STATIC / "index.html"
SCRIPT = STATIC / "orchestrator.js"
STYLESHEET = STATIC / "orchestrator.css"


def test_shell_lists_orchestrator_entry_and_section() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert 'data-view="orchestrator"' not in html
    assert 'id="view-orchestrator"' not in html
    assert 'href="/static/orchestrator.css"' not in html
    assert 'src="/static/orchestrator.js"' not in html
    assert 'names.push("orchestrator")' not in html
    assert '"orchestrator"' not in html


def test_orchestrator_assets_are_served() -> None:
    client = TestClient(create_app([]), base_url="http://localhost")

    assert client.get("/static/orchestrator.js").status_code == 404
    assert client.get("/static/orchestrator.css").status_code == 404


def test_orchestrator_view_is_safe_and_read_only() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert not SCRIPT.exists()
    assert not STYLESHEET.exists()
    assert "innerHTML" not in html
    assert "localStorage" not in html
    assert "sessionStorage" not in html
    assert "http://" not in html
    assert "https://" not in html


@pytest.mark.skipif(
    not SCRIPT.exists(),
    reason="Orchestrator view was retired; its rendering test only runs if the view returns.",
)
def test_orchestrator_view_renders_response_with_text_nodes() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Orchestrator rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    harness = r"""
class Node {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.className = "";
    this.textContent = "";
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
}
global.document = {
  createElement: (tag) => new Node(tag),
  createDocumentFragment: () => new Node("fragment"),
};
global.window = {};
const requested = [];
let payload = {};
let projects = [{ name: "demo" }];
global.fetch = async (url) => {
  requested.push(url);
  if (url === "/api/projects") {
    return { ok: true, json: async () => projects };
  }
  return { ok: true, json: async () => payload };
};
eval(process.argv[1]);
const flatten = (node) => [node, ...(node.children || []).flatMap(flatten)];
const render = async (data) => {
  payload = data;
  const container = new Node("section");
  await window.snodoViews.orchestrator(container);
  return {
    text: flatten(container).map((node) => node.textContent).filter(Boolean),
    classes: flatten(container).map((node) => node.className).filter(Boolean),
    nodes: flatten(container).map((node) => ({ tag: node.tagName, text: node.textContent })),
  };
};
(async () => {
  const valid = await render({
    label: "Proposed and illustrative. ADR 068 is Proposed; snodo does not launch an orchestrator agent today.",
    mode: { id: "producer", found: true },
    tools: [
      { name: "validate_task", origin: "always", note: "Runs the pre-execute validators." },
      { name: "write_file", origin: "granted", note: null },
    ],
    launch: {
      scope: "How a task coder is launched today; shown for reference.",
      program: "opencode",
      commands: {
        "1": ["opencode", "run", "<prompt>", "--dir", "<project root>"],
        "2": ["opencode", "run", "--format", "json", "<prompt>"],
      },
      confinement: { network: false, writes: "project only" },
      environment_variables: ["OPENCODE_CONFIG_CONTENT"],
      notes: ["snodo configures no MCP server for opencode today."],
    },
  });
  const missing = await render({
    label: "Proposed and illustrative. ADR 068 is Proposed; snodo does not launch an orchestrator agent today.",
    mode: { id: "missing-mode", found: false },
    tools: [],
    launch: {
      scope: "How a task coder is launched today; shown for reference.",
      program: "opencode",
      commands: {},
      confinement: {},
      environment_variables: [],
      notes: [],
    },
  });
  const error = await render({ error: "Protocol file is invalid or unreadable." });
  const escaped = await render({
    label: "<script>alert(1)</script>",
    mode: { id: "<b>mode</b>", found: true },
    tools: [{ name: "<img src=x>", origin: "always", note: "<b>note</b>" }],
    launch: {
      scope: "<i>scope</i>",
      program: "opencode",
      commands: { "1": ["<prompt>"] },
      confinement: { "<key>": "<value>" },
      environment_variables: ["<ENV>"],
      notes: ["<em>note</em>"],
    },
  });
  console.log(JSON.stringify({ requested, valid, missing, error, escaped }));
})();
"""
    result = subprocess.run(
        [node, "-e", harness, source], check=True, capture_output=True, text=True
    )
    rendered = json.loads(result.stdout)

    assert rendered["requested"][0] == "/api/projects"
    assert "/api/orchestrator?project=demo" in rendered["requested"]

    valid = rendered["valid"]
    for text in (
        "Proposed and illustrative. ADR 068 is Proposed; snodo does not launch an orchestrator agent today.",
        "producer",
        "Name",
        "Origin",
        "Note",
        "validate_task",
        "always",
        "Runs the pre-execute validators.",
        "write_file",
        "granted",
        "opencode",
        "opencode run <prompt> --dir <project root>",
        "opencode run --format json <prompt>",
        "network",
        "false",
        "writes",
        "project only",
        "OPENCODE_CONFIG_CONTENT",
        "snodo configures no MCP server for opencode today.",
    ):
        assert text in valid["text"]
    assert "orchestrator-label" in valid["classes"]
    assert "orchestrator-table" in valid["classes"]
    assert "orchestrator-command" in valid["classes"]
    assert any(node["tag"] == "pre" for node in valid["nodes"])

    missing = rendered["missing"]
    assert "missing-mode" in missing["text"]
    assert any("not found" in text.lower() for text in missing["text"])

    assert rendered["error"]["text"] == ["Protocol file is invalid or unreadable."]
    assert "view-message" in rendered["error"]["classes"]

    escaped = rendered["escaped"]
    assert "<script>alert(1)</script>" in escaped["text"]
    assert "<b>mode</b>" in escaped["text"]
    assert "<img src=x>" in escaped["text"]
    assert "<b>note</b>" in escaped["text"]
    assert "<i>scope</i>" in escaped["text"]
    assert "<prompt>" in escaped["text"]
    assert "<key>" in escaped["text"]
    assert "<value>" in escaped["text"]
    assert "<ENV>" in escaped["text"]
    assert "<em>note</em>" in escaped["text"]
