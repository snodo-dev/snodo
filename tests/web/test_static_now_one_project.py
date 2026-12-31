"""Run the Now page code for one chosen project."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "now.js"

HARNESS = r"""
const calls = { fetch: [] };
class Node {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.className = "";
    this.textContent = "";
    this.dataset = {};
    this.attributes = {};
    this.hidden = false;
    this.disabled = false;
    this.parentElement = null;
    this.listeners = [];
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
  closest(selector) {
    let node = this;
    while (node) {
      if (selector === "[data-now-root]" && node.dataset && node.dataset.nowRoot) return node;
      node = node.parentElement;
    }
    return null;
  }
  focus() {}
  scrollIntoView() {}
  querySelector(selector) { return queryAll(this, selector)[0] || null; }
  querySelectorAll(selector) { return queryAll(this, selector); }
}
function classesOf(node) { return String((node && node.className) || "").split(/\s+/).filter(Boolean); }
function queryAll(root, selector) {
  if (String(selector).startsWith(":scope > .")) {
    const name = String(selector).slice(":scope > .".length);
    return (root.children || []).filter((child) => child && typeof child === "object" && classesOf(child).includes(name));
  }
  const className = String(selector).startsWith(".") ? String(selector).slice(1) : null;
  const found = [];
  for (const child of root.children || []) {
    if (!child || typeof child !== "object") continue;
    if (className ? classesOf(child).includes(className) : child.tagName === selector) found.push(child);
    found.push(...queryAll(child, selector));
  }
  return found;
}
function all(node) {
  if (!node || typeof node !== "object") return [];
  return [node, ...(node.children || []).flatMap(all)];
}
function textOf(node) { return all(node).map((item) => item.textContent).filter(Boolean); }
function click(node) {
  const listener = (node.listeners || []).find((item) => item.type === "click");
  if (!listener) throw new Error("No click listener");
  return listener.callback({ stopPropagation() {}, preventDefault() {} });
}
function visible(node) {
  let current = node;
  while (current) {
    if (current.hidden) return false;
    current = current.parentElement;
  }
  return true;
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
global.CSS = { escape: (value) => String(value) };
global.navigator = { clipboard: { writeText: async () => {} } };
"""


def _project(
    name: str = "alpha",
    *,
    liveness: str = "working",
    last_activity_at: str | None = None,
    plans: list[dict] | None = None,
    outside_plan: list[dict] | None = None,
    reviews: list[dict] | None = None,
) -> dict:
    return {
        "name": name,
        "liveness": liveness,
        "last_activity_at": last_activity_at,
        "plans": plans or [],
        "outside_plan": outside_plan or [],
        "reviews": reviews or [],
    }


def _payload(
    projects: list[dict],
    *,
    waiting: list[dict] | None = None,
    counters: dict | None = None,
) -> dict:
    return {
        "window_hours": 24,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counters": counters or {
            "projects_active": len(projects),
            "plans": 0,
            "queues": 0,
            "waves": 0,
            "tasks": {"count": 0, "by_status": {}},
            "recons": {"count": 0, "running": 0, "completed": 0},
            "reviews": {"count": 0, "running": 0, "completed": 0},
            "commits": 0,
        },
        "projects": projects,
        "waiting": waiting or [],
    }


def _plan(name: str, status: str = "in_progress", task_id: str = "task-1") -> dict:
    return {
        "name": name,
        "wave": 1,
        "waves": 1,
        "last_activity_at": datetime.now(timezone.utc).isoformat(),
        "wave_groups": [{
            "id": 1,
            "total": 1,
            "status_counts": {status: 1},
            "tasks": [{
                "task_id": task_id,
                "status": status,
                "job": None,
                "elapsed_seconds": 60,
            }],
        }],
    }


def _run(data: dict, body: str) -> dict:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Now rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    script = f"const PAYLOAD = {json.dumps(data)};\n{HARNESS}\neval(process.argv[1]);\n(async () => {{\n{body}\n}})().catch((error) => {{ console.error(error); process.exit(1); }});\n"
    result = subprocess.run(
        [node, "-e", script, source], check=True, capture_output=True, text=True
    )
    return json.loads(result.stdout)


def test_page_fetches_the_chosen_project_and_refetch_uses_it() -> None:
    rendered = _run(_payload([_project("alpha")]), r"""
window.snodoProject = { query: () => "project=alpha" };
global.fetch = async (url) => {
  calls.fetch.push(String(url));
  return { ok: true, json: async () => PAYLOAD };
};
const container = new Node("main");
await window.snodoViews.now(container);
const refetch = all(container).find((node) => classesOf(node).includes("now-refetch"));
await window.snodoViews.now(container, true);
console.log(JSON.stringify({ fetch: calls.fetch, refetch: Boolean(refetch) }));
""")

    assert rendered["refetch"] is True
    assert rendered["fetch"] == ["/api/now?project=alpha", "/api/now?project=alpha"]


def test_page_without_project_choice_asks_without_a_project() -> None:
    rendered = _run(_payload([_project("alpha")]), r"""
global.fetch = async (url) => {
  calls.fetch.push(String(url));
  return { ok: true, json: async () => PAYLOAD };
};
const container = new Node("main");
await window.snodoViews.now(container);
console.log(JSON.stringify({ fetch: calls.fetch, text: textOf(container) }));
""")

    assert rendered["fetch"] == ["/api/now"]
    assert "alpha" in rendered["text"]
    assert "The dashboard could not be reached." not in rendered["text"]


def test_plans_are_shown_directly_with_activity_and_last_activity() -> None:
    last_activity = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    data = _payload([_project(
        "alpha",
        liveness="working",
        last_activity_at=last_activity,
        plans=[_plan("build", "in_progress")],
    )])
    rendered = _run(data, r"""
window.snodoProject = { query: () => "project=alpha" };
global.fetch = async () => ({ ok: true, json: async () => PAYLOAD });
const container = new Node("main");
await window.snodoViews.now(container);
const nodes = all(container);
const plan = nodes.find((node) => classesOf(node).includes("now-plan"));
const projectTitles = nodes.filter((node) => classesOf(node).includes("now-project-title"));
const projectOpeners = nodes.filter((node) =>
  classesOf(node).includes("now-expand") && textOf(node).includes("alpha"));
console.log(JSON.stringify({
  text: textOf(container),
  planText: plan ? textOf(plan) : [],
  planVisible: plan ? visible(plan) : false,
  projectTitles: projectTitles.length,
  projectOpeners: projectOpeners.length,
}));
""")

    assert rendered["planVisible"] is True
    assert any("build" in line for line in rendered["planText"])
    assert rendered["projectTitles"] == 0
    assert rendered["projectOpeners"] == 0
    assert "Working" in rendered["text"]
    assert "2h ago" in rendered["text"]


def test_active_projects_tile_is_gone_and_other_tiles_remain() -> None:
    rendered = _run(_payload([_project("alpha")]), r"""
window.snodoProject = { query: () => "project=alpha" };
global.fetch = async () => ({ ok: true, json: async () => PAYLOAD });
const container = new Node("main");
await window.snodoViews.now(container);
const nodes = all(container);
const cards = nodes.filter((node) => classesOf(node).includes("now-count")).map((card) => ({
  label: (all(card).find((item) => classesOf(item).includes("now-count-label")) || {}).textContent || "",
  text: textOf(card),
}));
console.log(JSON.stringify({ text: textOf(container), cards }));
""")

    assert "Active projects" not in rendered["text"]
    cards = rendered["cards"]
    assert "Active projects" not in {card["label"] for card in cards}
    assert [card["label"] for card in cards] == [
        "Plans / Queues", "Waves", "Tasks", "Recons", "Reviews", "Commits",
    ]


def test_empty_project_renders_a_quiet_page() -> None:
    data = _payload([_project(
        "alpha",
        liveness="no_recent_signal",
        last_activity_at=None,
        plans=[],
    )], counters={
        "projects_active": 0,
        "plans": 0,
        "queues": 0,
        "waves": 0,
        "tasks": {"count": 0, "by_status": {}},
        "recons": {"count": 0, "running": 0, "completed": 0},
        "reviews": {"count": 0, "running": 0, "completed": 0},
        "commits": 0,
    })
    rendered = _run(data, r"""
window.snodoProject = { query: () => "project=alpha" };
global.fetch = async () => ({ ok: true, json: async () => PAYLOAD });
const container = new Node("main");
await window.snodoViews.now(container);
console.log(JSON.stringify({
  text: textOf(container),
  plans: all(container).filter((node) => classesOf(node).includes("now-plan")).length,
}));
""")

    assert "alpha" in rendered["text"]
    assert "No recent signal" in rendered["text"]
    assert "Nothing is running." in rendered["text"]
    assert "Nothing is waiting on you." in rendered["text"]
    assert "The dashboard could not be reached." not in rendered["text"]
    assert rendered["plans"] == 0


def test_change_of_project_closes_opened_row_and_selection() -> None:
    first = _payload([_project(
        "alpha",
        liveness="working",
        last_activity_at=(datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
        plans=[_plan("shared", "completed", "done-task")],
    )])
    second = _payload([_project(
        "alpha",
        liveness="no_recent_signal",
        last_activity_at=None,
        plans=[_plan("shared", "completed", "done-task")],
    )])
    rendered = _run({"first": first, "second": second}, r"""
let chosen = "project=first";
let payload = PAYLOAD.first;
window.snodoProject = { query: () => chosen };
global.fetch = async (url) => {
  const value = String(url);
  if (value.startsWith("/api/now/spec")) return { ok: false, status: 404, json: async () => ({}) };
  calls.fetch.push(value);
  return { ok: true, json: async () => payload };
};
const container = new Node("main");
await window.snodoViews.now(container);
const findPlanRow = () => all(container).find((node) => classesOf(node).includes("now-plan-title"));
const planExpand = () => findPlanRow().children.find((node) => classesOf(node).includes("now-expand"));
click(planExpand());
const taskButton = all(container).find((node) => classesOf(node).includes("now-task-button"));
click(taskButton);
const opened = {
  expanded: planExpand().getAttribute("aria-expanded"),
  panel: all(container).some((node) => classesOf(node).includes("now-task-panel")),
};
chosen = "project=second";
payload = PAYLOAD.second;
await window.snodoViews.now(container);
const afterNodes = all(container);
console.log(JSON.stringify({
  opened,
  after: {
    expanded: planExpand().getAttribute("aria-expanded"),
    panel: afterNodes.some((node) => classesOf(node).includes("now-task-panel")),
    text: textOf(container),
    fetch: calls.fetch,
  },
}));
""")

    assert rendered["opened"] == {"expanded": "true", "panel": True}
    assert rendered["after"]["expanded"] == "false"
    assert rendered["after"]["panel"] is False
    assert "Working" not in rendered["after"]["text"]
    assert "No recent signal" in rendered["after"]["text"]
    assert rendered["after"]["fetch"] == ["/api/now?project=first", "/api/now?project=second"]
