"""Run the Now page code to check how orchestrator requests render."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "now.js"


def _render(requests: list[dict]) -> dict:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Now rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    payload = {
        "window_hours": 24,
        "generated_at": "2026-12-31T12:00:00+00:00",
        "counters": {
            "projects_active": 1,
            "plans": 0,
            "queues": 0,
            "waves": 0,
            "tasks": {"count": 0, "by_status": {}},
            "recons": {"count": 0, "running": 0, "completed": 0},
            "commits": 0,
        },
        "projects": [{
            "name": "project",
            "liveness": "no_recent_signal",
            "last_activity_at": None,
            "plans": [],
            "outside_plan": [],
            "requests": requests,
        }],
        "waiting": [],
        "requests": [{**request, "project": "project"} for request in requests],
    }
    harness = r"""
const calls = { fetch: [], listeners: [] };
class Node {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.className = "";
    this.textContent = "";
    this.dataset = {};
    this.attributes = {};
    this.hidden = false;
    this.style = { setProperty: (name, value) => { this.style[name] = value; } };
    this.classList = {
      add: (...names) => { const current = new Set(this.className.split(/\s+/).filter(Boolean)); names.forEach((name) => current.add(name)); this.className = [...current].join(" "); },
      remove: (...names) => { const current = new Set(this.className.split(/\s+/).filter(Boolean)); names.forEach((name) => current.delete(name)); this.className = [...current].join(" "); },
      contains: (name) => this.className.split(/\s+/).includes(name),
    };
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  setAttribute(name, value) { this.attributes[name] = value; }
  getAttribute(name) { return this.attributes[name] ?? null; }
  addEventListener(type, callback) { calls.listeners.push({ node: this, type, callback }); }
  closest() { return null; }
  focus() {}
  scrollIntoView() {}
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  querySelectorAll(selector) {
    const className = selector.startsWith(".") ? selector.slice(1) : null;
    const found = [];
    for (const child of this.children) {
      if (!child || typeof child !== "object") continue;
      if (className ? String(child.className || "").split(/\s+/).includes(className) : child.tagName === selector) found.push(child);
      if (typeof child.querySelectorAll === "function") found.push(...child.querySelectorAll(selector));
    }
    return found;
  }
}
global.document = {
  createElement: (tag) => new Node(tag),
  createDocumentFragment: () => new Node("fragment"),
  createTextNode: (text) => Object.assign(new Node("#text"), { textContent: text }),
  querySelectorAll: () => [],
};
global.window = {
  snodoViews: {},
  localStorage: { getItem: () => null, setItem: () => {} },
  setInterval: () => 1,
  clearInterval: () => {},
  matchMedia: () => ({ matches: false }),
};
Object.defineProperty(global, "navigator", { configurable: true, value: { clipboard: { writeText: async (value) => { calls.clipboard = value; } } } });
global.fetch = async (url) => { calls.fetch.push(String(url)); return { ok: true, json: async () => PAYLOAD }; };
eval(process.argv[1]);
(async () => {
  const container = new Node("main");
  await window.snodoViews.now(container);
  const all = (item) => [item, ...((item && item.children) || []).flatMap(all)];
  const nodes = all(container);
  const buttons = nodes.filter((item) => item.tagName === "button");
  const copy = buttons.find((item) => item.className === "now-request-copy");
  if (copy) {
    const listener = calls.listeners.find((item) => item.node === copy && item.type === "click");
    if (listener) await listener.callback();
  }
  console.log(JSON.stringify({
    text: nodes.map((item) => item.textContent).filter(Boolean),
    buttons: buttons.map((button) => ({ className: button.className, text: button.textContent })),
    tags: nodes.map((item) => item.tagName),
    clipboard: calls.clipboard || null,
    fetch: calls.fetch,
  }));
})();
"""
    script = f"const PAYLOAD = {json.dumps(payload)};\n{harness}"
    result = subprocess.run(
        [node, "-e", script, source], check=True, capture_output=True, text=True
    )
    return json.loads(result.stdout)


def test_page_shows_request_text_command_and_copy_button() -> None:
    rendered = _render([{
        "id": "req_1",
        "text": "Please cut the release",
        "asked_by": "release-orchestrator",
        "asked_at": "2026-12-31T10:00:00+00:00",
        "command": "snodo run --plan release",
    }])

    assert "Needs you" in rendered["text"]
    assert "release-orchestrator" in rendered["text"]
    assert "project" in rendered["text"]
    assert "Please cut the release" in rendered["text"]
    assert "2h ago" in rendered["text"]
    assert "snodo run --plan release" in rendered["text"]
    copy = next(button for button in rendered["buttons"] if button["className"] == "now-request-copy")
    assert "Copy" in copy["text"]
    assert rendered["clipboard"] == "snodo run --plan release"
    assert rendered["fetch"] == ["/api/now"]


def test_page_shows_two_requests_with_oldest_first_and_show_all() -> None:
    rendered = _render([
        {
            "id": "req_new",
            "text": "Newer request",
            "asked_by": "planner",
            "asked_at": "2026-12-31T11:00:00+00:00",
            "command": "snodo status",
        },
        {
            "id": "req_old",
            "text": "Older request",
            "asked_by": "producer",
            "asked_at": "2026-12-31T09:00:00+00:00",
            "command": "snodo requests",
        },
    ])

    assert "Older request" in rendered["text"]
    assert "Newer request" in rendered["text"]
    assert "and 1 more" in rendered["text"]
    assert any("Show all requests" in button["text"] for button in rendered["buttons"])
    assert sum(1 for button in rendered["buttons"] if button["className"] == "now-request-copy") == 2


def test_request_text_with_html_markup_stays_text() -> None:
    rendered = _render([{
        "id": "req_html",
        "text": "<b>not bold</b>",
        "asked_by": "orchestrator",
        "asked_at": "2026-12-31T11:00:00+00:00",
        "command": "snodo status",
    }])

    assert "<b>not bold</b>" in rendered["text"]
    assert "b" not in rendered["tags"]
    assert "not bold" not in rendered["text"]
