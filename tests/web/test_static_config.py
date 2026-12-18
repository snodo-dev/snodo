"""Static tests for the read-only web dashboard Config view."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from starlette.testclient import TestClient

from snodo.web.app import create_app


ROOT = Path(__file__).parents[2]
STATIC = ROOT / "snodo" / "web" / "static"
SHELL = STATIC / "index.html"
SCRIPT = STATIC / "config.js"
STYLESHEET = STATIC / "config.css"


def test_shell_lists_config_entry_and_section() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert 'data-view="config" data-hash="#/config">Config</button>' in html
    assert 'id="view-config" aria-label="Config" hidden' in html
    assert '"protocol", "config"]' in html
    assert html.index('data-view="protocol"') < html.index('data-view="config"')


def test_config_assets_are_served() -> None:
    client = TestClient(create_app([]), base_url="http://localhost")

    script = client.get("/static/config.js")
    stylesheet = client.get("/static/config.css")

    assert script.status_code == 200
    assert "window.snodoViews.config" in script.text
    assert stylesheet.status_code == 200
    assert ".config-section" in stylesheet.text


def test_config_view_registers_and_only_reads_the_config_endpoint() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "window.snodoViews.config" in source
    assert 'fetch("/api/config")' in source
    assert source.count("fetch(") == 1
    assert not re.search(r"\b(POST|PUT|DELETE|PATCH)\b", source)
    assert "method:" not in source
    assert "catch (_)" in source
    assert "The config dashboard could not be reached." in source


def test_config_assets_avoid_inserting_response_text_as_html() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    stylesheet = STYLESHEET.read_text(encoding="utf-8")

    assert "innerHTML" not in script
    assert "insertAdjacentHTML" not in script
    assert "outerHTML" not in script
    assert "createElement" in script
    assert "textContent" in script
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", stylesheet)
    assert "@import" not in stylesheet
    assert not re.search(r"https?://|url\(", stylesheet, re.IGNORECASE)


def test_config_view_renders_sections_with_text_nodes() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Config rendering"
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
let payload = {
  available: true,
  model_selection: {
    configured: true,
    selector: "jev",
    objective: "cost",
    applied_to: ["coder"],
    scorer: "shadow",
  },
  llm: {
    coder: { max_tool_turns: 12, timeout_seconds: 900, silence_timeout_seconds: 120 },
    validator: { max_tool_turns: 3 },
  },
};
let fail = false;
global.fetch = async (url) => {
  requested.push(url);
  if (fail) throw new Error("down");
  return { ok: true, json: async () => payload };
};
eval(process.argv[1]);
const flatten = (node) => [node, ...(node.children || []).flatMap(flatten)];
const render = async (data, shouldFail = false) => {
  payload = data;
  fail = shouldFail;
  const container = new Node("section");
  await window.snodoViews.config(container);
  return {
    text: flatten(container).map((node) => node.textContent).filter(Boolean),
    classes: flatten(container).map((node) => node.className).filter(Boolean),
  };
};
(async () => {
  const configured = await render(payload);
  const unconfigured = await render({
    available: true,
    model_selection: { configured: false },
    llm: { coder: { max_tool_turns: 4 }, validator: { max_tool_turns: 2 } },
  });
  const unavailable = await render({ available: false, reason: "User configuration is unavailable." });
  const failed = await render(payload, true);
  console.log(JSON.stringify({ requested, configured, unconfigured, unavailable, failed }));
})();
"""
    result = subprocess.run(
        [node, "-e", harness, source], check=True, capture_output=True, text=True
    )
    rendered = json.loads(result.stdout)

    assert rendered["requested"] == ["/api/config"] * 4
    configured = rendered["configured"]
    for text in (
        "Model selection",
        "Selector",
        "jev",
        "Objective",
        "cost",
        "Applied to",
        "coder",
        "Scorer",
        "shadow",
        "Coder limits",
        "Max tool turns",
        "12",
        "900",
        "120",
        "Validator limits",
        "3",
    ):
        assert text in configured["text"]
    assert "config-list" in configured["classes"]
    assert "Model selection is not configured." in rendered["unconfigured"]["text"]
    assert "User configuration is unavailable." in rendered["unavailable"]["text"]
    assert "The config dashboard could not be reached." in rendered["failed"]["text"]
