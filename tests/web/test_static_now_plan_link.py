"""Run the Now page code with the chosen project."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).parents[2]
SCRIPT = ROOT / "snodo/web/static/now.js"
STYLE = ROOT / "snodo/web/static/now.css"

HARNESS = r"""
const assert = require("node:assert/strict");
const calls = { fetch: [], open: [] };
class Node {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.className = "";
    this.textContent = "";
    this.dataset = {};
    this.attributes = {};
    this.hidden = false;
    this.disabled = false;
    this.parentElement = null;
    this.listeners = [];
    this.isConnected = true;
    this.style = { setProperty: (name, value) => { this.style[name] = value; } };
    this.classList = {
      add: (...names) => { const current = new Set(this.className.split(/\s+/).filter(Boolean)); names.forEach((name) => current.add(name)); this.className = [...current].join(" "); },
      remove: (...names) => { const current = new Set(this.className.split(/\s+/).filter(Boolean)); names.forEach((name) => current.delete(name)); this.className = [...current].join(" "); },
      contains: (name) => this.className.split(/\s+/).includes(name),
    };
  }
  append(...nodes) {
    for (const node of nodes) {
      if (node && typeof node === "object") node.parentElement = this;
      this.children.push(node);
    }
  }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  addEventListener(type, callback) { this.listeners.push({ type, callback }); }
  focus() {}
  scrollIntoView() {}
  querySelector(selector) { return queryAll(this, selector)[0] || null; }
  querySelectorAll(selector) { return queryAll(this, selector); }
}
function classesOf(node) { return String((node && node.className) || "").split(/\s+/).filter(Boolean); }
function queryAll(root, selector) {
  const className = String(selector).startsWith(".") ? String(selector).slice(1) : null;
  const found = [];
  for (const child of root.children || []) {
    if (!child || typeof child !== "object") continue;
    if (className ? classesOf(child).includes(className) : child.tag === selector) found.push(child);
    found.push(...queryAll(child, selector));
  }
  return found;
}
function all(node) {
  if (!node || typeof node !== "object") return [];
  return [node, ...(node.children || []).flatMap(all)];
}
function click(node) {
  const listener = (node.listeners || []).find((item) => item.type === "click");
  if (!listener) throw new Error("No click listener");
  return listener.callback({ stopPropagation() {}, preventDefault() {} });
}
global.document = {
  createElement: (tag) => new Node(tag),
  createDocumentFragment: () => new Node("fragment"),
  createTextNode: (text) => Object.assign(new Node("#text"), { textContent: text }),
  querySelector: () => null,
  querySelectorAll: () => [],
  head: { append() {} },
};
global.window = {
  snodoViews: {},
  localStorage: { getItem: () => null, setItem: () => {} },
  setInterval: () => 1,
  clearInterval: () => {},
  matchMedia: () => ({ matches: false }),
  snodoPlan: { mount() {}, liveModal: { open(options) { calls.open.push(options); } } },
};
global.CSS = { escape: (value) => String(value) };
global.navigator = { clipboard: { writeText: async () => {} } };
global.fetch = async (url) => {
  const value = String(url);
  calls.fetch.push(value);
  if (value.startsWith("/api/now/spec")) return { ok: true, json: async () => ({ markdown: "Spec" }) };
  return { ok: true, json: async () => PAYLOAD };
};
"""


def _payload(project_name: str = "shop", plan_name: str = "Plan A", task_id: str = "task-1") -> dict:
    return {
        "window_hours": 24,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counters": {
            "plans": 1,
            "queues": 0,
            "waves": 1,
            "tasks": {"count": 1, "by_status": {"in_progress": 1}},
            "recons": {"count": 0, "running": 0, "completed": 0},
            "reviews": {"count": 0, "running": 0, "completed": 0},
            "commits": 0,
        },
        "projects": [{
            "name": project_name,
            "liveness": "working",
            "last_activity_at": datetime.now(timezone.utc).isoformat(),
            "plans": [{
                "name": plan_name,
                "wave": 1,
                "waves": 1,
                "last_activity_at": datetime.now(timezone.utc).isoformat(),
                "wave_groups": [{
                    "id": 1,
                    "total": 1,
                    "status_counts": {"in_progress": 1},
                    "tasks": [{
                        "task_id": task_id,
                        "status": "in_progress",
                        "job": None,
                        "elapsed_seconds": 60,
                    }],
                }],
            }],
            "outside_plan": [],
            "reviews": [],
        }],
        "waiting": [],
    }


def _run(body: str, payload: dict | None = None) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Now rendering"
    data = payload if payload is not None else _payload()
    script = (
        f"const PAYLOAD = {json.dumps(data)};\n"
        + HARNESS
        + "\neval(process.argv[1]);\n(async () => {\n"
        + body
        + "\n})().catch((error) => { console.error(error); process.exitCode = 1; });\n"
    )
    result = subprocess.run(
        [node, "-e", script, SCRIPT.read_text(encoding="utf-8")],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def _assertions() -> str:
    return r"""
const projectName = all(container).find((node) => classesOf(node).includes("now-project-name"));
const openPlan = all(container).find((node) => classesOf(node).includes("now-plan-open"));
const graph = all(container).find((node) => classesOf(node).includes("now-plan-graph"));
assert.equal(projectName.textContent, "shop");
assert.equal(openPlan.href, `#/plan?project=${encodeURIComponent(EXPECTED)}&plan=Plan%20A&autoplay=1`);
await click(graph);
assert.deepEqual(calls.open.at(-1), { project: EXPECTED, plan: "Plan A" });
const task = all(container).find((node) => classesOf(node).includes("now-task-button"));
click(task);
await new Promise((resolve) => setTimeout(resolve, 0));
const spec = calls.fetch.at(-1);
assert.equal(spec, `/api/now/spec?project=${encodeURIComponent(EXPECTED)}&plan=Plan%20A&task=task-1`);
"""


def test_two_projects_with_the_same_folder_name_use_the_chosen_path() -> None:
    chosen = "/two work/shop"
    body = (
        f"const EXPECTED = {json.dumps(chosen)};\n"
        + r"""
const projects = [
  { name: "shop", path: "/one/shop" },
  { name: "shop", path: "/two work/shop" },
];
window.snodoProject = {
  chosen: () => projects[1].path,
  query: () => `project=${encodeURIComponent(projects[1].path)}`,
};
const container = new Node("main");
await window.snodoViews.now(container);
assert.equal(calls.fetch[0], `/api/now?project=${encodeURIComponent(EXPECTED)}`);
"""
        + _assertions()
    )
    _run(body)


def test_one_project_uses_its_folder_name() -> None:
    body = (
        'const EXPECTED = "shop";\n'
        + r"""
window.snodoProject = {
  chosen: () => "shop",
  query: () => "project=shop",
};
const container = new Node("main");
await window.snodoViews.now(container);
assert.equal(calls.fetch[0], "/api/now?project=shop");
"""
        + _assertions()
    )
    _run(body)


def test_missing_project_choice_uses_the_folder_name() -> None:
    body = (
        'const EXPECTED = "shop";\n'
        + r"""
delete window.snodoProject;
const container = new Node("main");
await window.snodoViews.now(container);
assert.equal(calls.fetch[0], "/api/now");
"""
        + _assertions()
    )
    _run(body)


def test_empty_project_choice_uses_the_folder_name() -> None:
    body = (
        'const EXPECTED = "shop";\n'
        + r"""
window.snodoProject = {
  chosen: () => "",
  query: () => "",
};
const container = new Node("main");
await window.snodoViews.now(container);
assert.equal(calls.fetch[0], "/api/now");
"""
        + _assertions()
    )
    _run(body)


def test_open_plan_link_is_a_sibling_with_encoded_route_and_accessible_label() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    loop = source.split("for (const plan of plans) {", 1)[1].split("const waveList =", 1)[0]
    assert 'element("a", "Open plan", "now-plan-open")' in loop
    assert '#/plan?project=${encodeURIComponent(project.name)}' in loop
    assert '&plan=${encodeURIComponent(plan.name)}&autoplay=1' in loop
    assert 'openPlan.setAttribute("aria-label", `Open plan ${plan.name}`)' in loop
    assert 'openPlan.addEventListener("click", (event) => event.stopPropagation())' in loop
    assert 'planRow.row.append(openPlan)' in loop
    assert 'planRow.button.append(openPlan)' not in loop


def test_open_plan_link_matches_graph_button_styles() -> None:
    assert '.now-plan-graph, .now-plan-open {' in STYLE.read_text(encoding="utf-8")
    assert '.now-plan-graph:hover, .now-plan-open:hover {' in STYLE.read_text(encoding="utf-8")
    assert '.now-plan-graph:focus-visible, .now-plan-open:focus-visible {' in STYLE.read_text(encoding="utf-8")
