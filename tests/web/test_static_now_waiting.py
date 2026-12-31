"""Run the Now page code to check the waiting section and the nothing-waiting line."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "now.js"


def _render(
    requests: list[dict] | None = None,
    tasks: list[dict] | None = None,
    waiting: list[dict] | None = None,
) -> dict:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Now rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    requests = requests or []
    tasks = tasks or []
    waiting = waiting or []
    payload = {
        "window_hours": 24,
        "generated_at": "2026-12-31T12:00:00+00:00",
        "counters": {
            "projects_active": 0,
            "plans": 0,
            "queues": 0,
            "waves": 0,
            "tasks": {"count": len(tasks), "by_status": {}},
            "recons": {"count": 0, "running": 0, "completed": 0},
            "commits": 0,
        },
        "projects": [{
            "name": "project",
            "liveness": "no_recent_signal",
            "last_activity_at": None,
            "plans": [],
            "outside_plan": tasks,
            "requests": requests,
        }],
        "waiting": waiting,
        "requests": [{**request, "project": "project"} for request in requests],
    }
    harness = r"""
class Node {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.className = "";
    this.textContent = "";
    this.dataset = {};
    this.attributes = {};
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
  addEventListener() {}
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
global.fetch = async () => ({ ok: true, json: async () => PAYLOAD });
eval(process.argv[1]);
(async () => {
  const container = new Node("main");
  await window.snodoViews.now(container);
  const all = (item) => [item, ...((item && item.children) || []).flatMap(all)];
  const nodes = all(container);
  console.log(JSON.stringify({
    text: nodes.map((item) => item.textContent).filter(Boolean),
    headings: nodes.filter((item) => item.tagName === "h2").map((item) => item.textContent),
  }));
})();
"""
    script = f"const PAYLOAD = {json.dumps(payload)};\n{harness}"
    result = subprocess.run(
        [node, "-e", script, source], check=True, capture_output=True, text=True
    )
    return json.loads(result.stdout)


def test_nothing_at_all_says_nothing_is_waiting_without_the_section() -> None:
    rendered = _render()

    assert "Nothing is waiting on you." in rendered["text"]
    assert "Not in main yet" not in rendered["text"]
    assert rendered["headings"] == ["In flight"]


def test_a_request_does_not_say_nothing_is_waiting() -> None:
    rendered = _render(requests=[{
        "id": "req_1",
        "text": "Please cut the release",
        "asked_by": "release-orchestrator",
        "asked_at": "2026-12-31T10:00:00+00:00",
        "command": "snodo run --plan release",
    }])

    assert "Needs you" in rendered["text"]
    assert "Please cut the release" in rendered["text"]
    assert "Nothing is waiting on you." not in rendered["text"]


def test_a_needs_you_ticket_does_not_say_nothing_is_waiting() -> None:
    rendered = _render(tasks=[{
        "task_id": "needs",
        "status": "failed",
        "job": None,
        "elapsed_seconds": 7200,
        "stop_label": "Needs you",
        "seconds_since_stop": 7200,
    }])

    assert "Needs you" in rendered["text"]
    assert "Nothing is waiting on you." not in rendered["text"]


def test_a_sorted_out_ticket_still_says_nothing_is_waiting() -> None:
    rendered = _render(tasks=[{
        "task_id": "sorted",
        "status": "blocked",
        "job": None,
        "elapsed_seconds": 60,
        "stop_label": "Stopped, being sorted out",
        "seconds_since_stop": 60,
    }])

    assert "Stopped, being sorted out" in rendered["text"]
    assert "Needs you" not in rendered["text"]
    assert "Nothing is waiting on you." in rendered["text"]


def test_a_plan_not_merged_is_listed_under_not_in_main_yet() -> None:
    rendered = _render(waiting=[{
        "kind": "not_in_main",
        "project": "project",
        "plan": "release",
    }])

    assert "Not in main yet" in rendered["headings"]
    assert any("release: all tasks completed, not merged into main" in text for text in rendered["text"])
    assert "Nothing is waiting on you." not in rendered["text"]
