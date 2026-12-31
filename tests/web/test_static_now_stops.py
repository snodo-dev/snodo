"""Run the Now page code to check which stopped ticket the strip shows."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "now.js"


def _strip(tasks: list[dict]) -> dict:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Now rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    payload = {
        "window_hours": 24,
        "generated_at": "2026-12-31T00:00:00+00:00",
        "counters": {
            "projects_active": 1,
            "plans": 0,
            "queues": 0,
            "waves": 0,
            "tasks": {"count": len(tasks), "by_status": {}},
            "recons": {"count": 0, "running": 0, "completed": 0},
            "commits": 0,
        },
        "projects": [{
            "name": "project",
            "liveness": "reporting_not_progressing",
            "last_activity_at": None,
            "plans": [],
            "outside_plan": tasks,
        }],
        "waiting": [],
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
  const strip = all(container).find((item) => item.className === "now-attention-strip");
  const children = strip ? strip.children.map((child) => ({ className: child.className, text: child.textContent })) : [];
  console.log(JSON.stringify({ children, text: all(strip || new Node("empty")).map((item) => item.textContent).filter(Boolean) }));
})();
"""
    script = f"const PAYLOAD = {json.dumps(payload)};\n{harness}"
    result = subprocess.run(
        [node, "-e", script, source], check=True, capture_output=True, text=True
    )
    return json.loads(result.stdout)


def test_strip_picks_a_ticket_that_needs_a_person_first() -> None:
    rendered = _strip([
        {"task_id": "sorted", "status": "blocked", "job": None, "elapsed_seconds": 60,
         "stop_label": "Stopped, being sorted out", "seconds_since_stop": 60},
        {"task_id": "needs", "status": "failed", "job": None, "elapsed_seconds": 7200,
         "stop_label": "Needs you", "seconds_since_stop": 7200},
        {"task_id": "old", "status": "errored", "job": None, "elapsed_seconds": 7200,
         "stop_label": "Stopped, not picked up", "seconds_since_stop": 7200},
    ])

    assert rendered["children"][0] == {"className": "now-attention-status", "text": "Needs you"}
    assert rendered["children"][1]["text"] == "2h ago"
    assert rendered["children"][2]["text"] == "needs · Outside a plan"
    assert "sorted · Outside a plan" not in rendered["text"]
    assert "and 2 more" in rendered["text"]


def test_strip_takes_an_unpicked_stop_over_a_newer_sorted_out_one() -> None:
    rendered = _strip([
        {"task_id": "sorted", "status": "blocked", "job": None, "elapsed_seconds": 60,
         "stop_label": "Stopped, being sorted out", "seconds_since_stop": 60},
        {"task_id": "unpicked", "status": "errored", "job": None, "elapsed_seconds": 7200,
         "stop_label": "Stopped, not picked up", "seconds_since_stop": 7200},
    ])

    assert rendered["children"][0]["text"] == "Stopped, not picked up"
    assert rendered["children"][1]["text"] == "2h ago"
    assert rendered["children"][2]["text"] == "unpicked · Outside a plan"
    assert "sorted · Outside a plan" not in rendered["text"]


def test_strip_takes_the_newest_stop_when_none_need_a_person() -> None:
    rendered = _strip([
        {"task_id": "older", "status": "blocked", "job": None, "elapsed_seconds": 600,
         "stop_label": "Stopped, being sorted out", "seconds_since_stop": 600},
        {"task_id": "newer", "status": "failed", "job": None, "elapsed_seconds": 120,
         "stop_label": "Stopped, being sorted out", "seconds_since_stop": 120},
        {"task_id": "running-again", "status": "failed", "job": None, "elapsed_seconds": 10,
         "superseded": False},
    ])

    assert rendered["children"][0]["text"] == "Stopped, being sorted out"
    assert rendered["children"][1]["text"] == "2m ago"
    assert rendered["children"][2]["text"] == "newer · Outside a plan"
    assert "running-again" not in rendered["text"]
    assert "older · Outside a plan" not in rendered["text"]


def test_strip_skips_superseded_rows() -> None:
    rendered = _strip([
        {"task_id": "superseded", "status": "failed", "job": None, "elapsed_seconds": 60,
         "superseded": True, "stop_label": "Needs you", "seconds_since_stop": 60},
        {"task_id": "current", "status": "failed", "job": None, "elapsed_seconds": 600,
         "stop_label": "Stopped, being sorted out", "seconds_since_stop": 600},
    ])

    assert rendered["children"][2]["text"] == "current · Outside a plan"
    assert "superseded · Outside a plan" not in rendered["text"]
