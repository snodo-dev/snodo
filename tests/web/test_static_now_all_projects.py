"""Run the Now page code for the All projects choice."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "now.js"

HARNESS = r"""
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
  const text = String(selector);
  const dataKey = text.match(/^\[data-task-key="(.*)"\]$/);
  const className = text.startsWith(".") ? text.slice(1) : null;
  const found = [];
  for (const child of root.children || []) {
    if (!child || typeof child !== "object") continue;
    let match = false;
    if (dataKey) match = child.dataset && child.dataset.taskKey === dataKey[1].replace(/\\(.)/g, "$1");
    else if (className) match = classesOf(child).includes(className);
    else match = child.tagName === text;
    if (match) found.push(child);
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
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
global.document = {
  createElement: (tag) => new Node(tag),
  createDocumentFragment: () => new Node("fragment"),
  createTextNode: (text) => Object.assign(new Node("#text"), { textContent: text }),
  querySelector: () => null,
  querySelectorAll: () => [],
  head: { append() {} },
  hidden: false,
  visibilityState: "visible",
  listeners: {},
  addEventListener(type, callback) { (this.listeners[type] ||= []).push(callback); },
  removeEventListener() {},
  dispatch(type) { for (const callback of this.listeners[type] || []) callback({ type }); },
};
global.window = {
  snodoViews: {},
  localStorage: { getItem: () => null, setItem: () => {} },
  setInterval: () => 1,
  clearInterval: () => {},
  matchMedia: () => ({ matches: false }),
  listeners: {},
  addEventListener(type, callback) { (this.listeners[type] ||= []).push(callback); },
  removeEventListener() {},
};
global.CSS = { escape: (value) => String(value) };
global.navigator = { clipboard: { writeText: async () => {} } };
"""


def _counters(
    *,
    active: int = 1,
    plans: int = 0,
    queues: int = 0,
    waves: int = 0,
    tasks: int = 0,
    by_status: dict | None = None,
    recons: dict | None = None,
    reviews: dict | None = None,
    commits: int | None = 0,
) -> dict:
    return {
        "projects_active": active,
        "plans": plans,
        "queues": queues,
        "waves": waves,
        "tasks": {"count": tasks, "by_status": by_status or {}},
        "recons": recons if recons is not None else {"count": 0, "running": 0, "completed": 0},
        "reviews": reviews if reviews is not None else {"count": 0, "running": 0, "completed": 0},
        "commits": commits,
    }


def _plan(name: str, status: str = "in_progress", task_id: str = "task-1", *, stopped: dict | None = None) -> dict:
    task = {
        "task_id": task_id,
        "status": status,
        "job": None,
        "elapsed_seconds": 60,
    }
    if stopped:
        task.update(stopped)
    return {
        "name": name,
        "wave": 1,
        "waves": 1,
        "last_activity_at": "2026-12-31T11:59:00+00:00",
        "wave_groups": [{
            "id": 1,
            "total": 1,
            "status_counts": {status: 1},
            "tasks": [task],
        }],
    }


def _payload(
    name: str,
    *,
    liveness: str = "working",
    last_activity_at: str | None = "2026-12-31T11:55:00+00:00",
    generated_at: str = "2026-12-31T12:00:00+00:00",
    plans: list[dict] | None = None,
    outside_plan: list[dict] | None = None,
    reviews: list[dict] | None = None,
    requests: list[dict] | None = None,
    waiting: list[dict] | None = None,
    counters: dict | None = None,
) -> dict:
    row = {
        "name": name,
        "liveness": liveness,
        "last_activity_at": last_activity_at,
        "plans": plans or [],
        "outside_plan": outside_plan or [],
        "reviews": reviews or [],
        "requests": requests or [],
    }
    return {
        "window_hours": 24,
        "generated_at": generated_at,
        "counters": counters or _counters(),
        "projects": [row],
        "waiting": waiting or [],
        "requests": [{**request, "project": name} for request in (requests or [])],
    }


def _run(body: str, data: dict | None = None) -> dict:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Now rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    script = (
        f"const DATA = {json.dumps(data or {})};\n"
        + HARNESS
        + "\neval(process.argv[1]);\n(async () => {\n"
        + body
        + "\n})().catch((error) => { console.error(error); process.exitCode = 1; });\n"
    )
    result = subprocess.run(
        [node, "-e", script, source], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout, result.stderr
    return json.loads(result.stdout)


def test_projects_are_asked_for_current_first_three_at_once_and_shown_as_they_arrive() -> None:
    names = ["idle-b", "alpha", "current", "delta", "echo"]
    projects = [
        {"name": name, "path": f"/work/{name}", "current": name == "current"}
        for name in names
    ]
    payloads = {name: _payload(name) for name in names}
    rendered = _run(r"""
const PROJECTS = DATA.projects;
const PAYLOADS = DATA.payloads;
const pending = [];
let active = 0;
let maxActive = 0;
global.fetch = (url) => {
  const value = decodeURIComponent(String(url).split("project=")[1]);
  let settle;
  const promise = new Promise((resolve, reject) => {
    settle = {
      respond: () => { active -= 1; resolve({ ok: true, json: async () => PAYLOADS[value] }); },
      fail: () => { active -= 1; reject(new Error("failed")); },
    };
  });
  active += 1;
  maxActive = Math.max(maxActive, active);
  const entry = { url: String(url), value, responded: false, ...settle };
  pending.push(entry);
  return promise;
};
window.snodoProject = {
  isAll: () => true,
  query: () => "",
  chosen: () => "",
  load: async () => PROJECTS,
};
const container = new Node("main");
const done = window.snodoViews.now(container);
await flush();
const initial = pending.map((item) => item.value);
const initialText = textOf(container);
const initialProgress = initialText.some((line) => line.includes("0 of 5 projects"));
pending[0].responded = true;
pending[0].respond();
await flush();
const afterFirstText = textOf(container);
const afterFirst = {
  progress: afterFirstText.some((line) => line.includes("1 of 5 projects")),
  currentVisible: afterFirstText.includes("current"),
  othersHidden: !afterFirstText.includes("idle-b") && !afterFirstText.includes("alpha"),
  requests: pending.map((item) => item.value),
};
let index = 0;
while (index < pending.length) {
  const item = pending[index];
  if (!item.responded) {
    item.responded = true;
    item.respond();
    await flush();
  }
  index += 1;
}
await done;
const finalText = textOf(container);
console.log(JSON.stringify({
  initial,
  initialProgress,
  maxActive,
  afterFirst,
  order: pending.map((item) => item.value),
  finalMax: maxActive,
  finalHasProgress: finalText.some((line) => line.includes("of 5 projects")),
  finalNames: names.filter((name) => finalText.includes(name)),
}));
""".replace("names.filter", "DATA.names.filter"), {"projects": projects, "payloads": payloads, "names": names})

    assert rendered["initial"] == ["current", "idle-b", "alpha"]
    assert rendered["initialProgress"] is True
    assert rendered["maxActive"] == 3
    assert rendered["afterFirst"] == {
        "progress": True,
        "currentVisible": True,
        "othersHidden": True,
        "requests": ["current", "idle-b", "alpha", "delta"],
    }
    assert rendered["order"] == ["current", "idle-b", "alpha", "delta", "echo"]
    assert rendered["finalMax"] == 3
    assert rendered["finalHasProgress"] is False
    assert rendered["finalNames"] == ["idle-b", "alpha", "current", "delta", "echo"]


def test_tiles_are_sums_of_loaded_projects_with_active_projects_and_rows_are_ordered() -> None:
    payloads = {
        "alpha": _payload(
            "alpha",
            liveness="no_recent_signal",
            last_activity_at="2026-12-31T11:30:00+00:00",
            counters=_counters(
                active=1,
                plans=2,
                queues=1,
                waves=3,
                tasks=5,
                by_status={"completed": 4, "running": 1},
                recons={"count": 2, "running": 1, "completed": 1},
                reviews={"count": 1, "running": 0, "completed": 1},
                commits=7,
            ),
        ),
        "beta": _payload(
            "beta",
            liveness="working",
            last_activity_at="2026-12-31T10:00:00+00:00",
            counters=_counters(
                active=1,
                plans=1,
                queues=2,
                waves=2,
                tasks=2,
                by_status={"completed": 2},
                recons={"count": 1, "running": 0, "completed": 1},
                reviews={"count": 2, "running": 1, "completed": 1},
                commits=3,
            ),
        ),
    }
    projects = [
        {"name": "alpha", "path": "/work/alpha", "current": False},
        {"name": "beta", "path": "/work/beta", "current": False},
    ]
    rendered = _run(r"""
const PROJECTS = DATA.projects;
const PAYLOADS = DATA.payloads;
global.fetch = async (url) => {
  const value = decodeURIComponent(String(url).split("project=")[1]);
  return { ok: true, json: async () => PAYLOADS[value] };
};
window.snodoProject = {
  isAll: () => true,
  query: () => "",
  chosen: () => "",
  load: async () => PROJECTS,
};
const container = new Node("main");
await window.snodoViews.now(container);
const nodes = all(container);
const cards = nodes.filter((node) => classesOf(node).includes("now-count")).map((card) => ({
  label: (all(card).find((item) => classesOf(item).includes("now-count-label")) || {}).textContent || "",
  number: (all(card).find((item) => classesOf(item).includes("now-count-number")) || {}).textContent || "",
  text: textOf(card),
}));
const rows = nodes.filter((node) => classesOf(node).includes("now-project") && classesOf(node).includes("now-fleet") === false)
  .map((node) => (all(node).find((item) => classesOf(item).includes("now-project-name")) || {}).textContent || "")
  .filter(Boolean);
console.log(JSON.stringify({ cards, rows }));
""", {"projects": projects, "payloads": payloads})

    labels = [card["label"] for card in rendered["cards"]]
    assert labels == [
        "Active projects",
        "Plans / Queues",
        "Waves",
        "Tasks",
        "Recons",
        "Reviews",
        "Commits",
    ]
    numbers = {card["label"]: card["number"] for card in rendered["cards"]}
    assert numbers == {
        "Active projects": "2",
        "Plans / Queues": "3",
        "Waves": "5",
        "Tasks": "7",
        "Recons": "3",
        "Reviews": "3",
        "Commits": "10",
    }
    tasks_card = next(card for card in rendered["cards"] if card["label"] == "Tasks")
    assert any("completed 6" in line for line in tasks_card["text"])
    assert any("running 1" in line for line in tasks_card["text"])
    assert any("Queues 3" in line for line in next(card for card in rendered["cards"] if card["label"] == "Plans / Queues")["text"])
    # Working projects come before idle ones even when their last activity is older.
    assert rendered["rows"] == ["beta", "alpha"]


def test_a_failed_project_has_its_own_row_and_does_not_affect_the_others() -> None:
    projects = [
        {"name": "alpha", "path": "/work/alpha", "current": False},
        {"name": "beta", "path": "/work/beta", "current": False},
        {"name": "gamma", "path": "/work/gamma", "current": False},
    ]
    payloads = {
        "alpha": _payload(
            "alpha",
            plans=[_plan("alpha-plan")],
            counters=_counters(active=1, plans=1, tasks=1, by_status={"in_progress": 1}),
        ),
        "gamma": _payload(
            "gamma",
            plans=[_plan("gamma-plan")],
            counters=_counters(active=1, plans=1, tasks=1, by_status={"in_progress": 1}),
        ),
    }
    rendered = _run(r"""
const PROJECTS = DATA.projects;
const PAYLOADS = DATA.payloads;
global.fetch = async (url) => {
  const value = decodeURIComponent(String(url).split("project=")[1]);
  if (value === "beta") throw new Error("request failed");
  return { ok: true, json: async () => PAYLOADS[value] };
};
window.snodoProject = {
  isAll: () => true,
  query: () => "",
  chosen: () => "",
  load: async () => PROJECTS,
};
const container = new Node("main");
await window.snodoViews.now(container);
const nodes = all(container);
const failed = nodes.filter((node) => classesOf(node).includes("now-project-failed"));
const rows = nodes.filter((node) => classesOf(node).includes("now-project") && classesOf(node).includes("now-fleet") === false);
const cards = nodes.filter((node) => classesOf(node).includes("now-count")).map((card) => ({
  label: (all(card).find((item) => classesOf(item).includes("now-count-label")) || {}).textContent || "",
  number: (all(card).find((item) => classesOf(item).includes("now-count-number")) || {}).textContent || "",
}));
const text = textOf(container);
console.log(JSON.stringify({
  text,
  failedCount: failed.length,
  failedText: failed.flatMap((node) => textOf(node)),
  rowCount: rows.length,
  cards,
}));
""", {"projects": projects, "payloads": payloads})

    assert rendered["failedCount"] == 1
    assert any("beta" in line for line in rendered["failedText"])
    assert any("could not be loaded" in line for line in rendered["failedText"])
    assert rendered["rowCount"] == 3
    assert "alpha-plan" in rendered["text"]
    assert "gamma-plan" in rendered["text"]
    assert not any("of 3 projects" in line for line in rendered["text"])
    active = next(card for card in rendered["cards"] if card["label"] == "Active projects")
    assert active["number"] == "2"


def test_an_opened_project_row_stays_open_after_a_new_answer() -> None:
    payloads = {
        "alpha1": _payload(
            "alpha",
            last_activity_at="2026-12-31T11:59:00+00:00",
            plans=[_plan("plan-one")],
            counters=_counters(plans=1, tasks=1, by_status={"in_progress": 1}),
        ),
        "alpha2": _payload(
            "alpha",
            last_activity_at="2026-12-31T11:59:30+00:00",
            plans=[_plan("plan-two")],
            counters=_counters(plans=1, tasks=1, by_status={"in_progress": 1}),
        ),
        "beta": _payload(
            "beta",
            last_activity_at="2026-12-31T09:00:00+00:00",
            plans=[_plan("beta-plan")],
            counters=_counters(plans=1, tasks=1, by_status={"in_progress": 1}),
        ),
    }
    projects = [
        {"name": "alpha", "path": "/work/alpha", "current": True},
        {"name": "beta", "path": "/work/beta", "current": False},
    ]
    rendered = _run(r"""
const PROJECTS = DATA.projects;
const PAYLOADS = DATA.payloads;
const base = Date.parse("2026-12-31T12:00:00+00:00");
let fakeNow = base;
Date.now = () => fakeNow;
let round = 1;
const calls = [];
global.fetch = async (url) => {
  const value = decodeURIComponent(String(url).split("project=")[1]);
  calls.push(value);
  const key = value === "alpha" ? (round === 1 ? "alpha1" : "alpha2") : "beta";
  return { ok: true, json: async () => PAYLOADS[key] };
};
window.snodoProject = {
  isAll: () => true,
  query: () => "",
  chosen: () => "",
  load: async () => PROJECTS,
};
const container = new Node("main");
const projectNode = (name) => all(container).find((node) =>
  classesOf(node).includes("now-project") && !classesOf(node).includes("now-fleet")
  && (all(node).find((item) => classesOf(item).includes("now-project-name")) || {}).textContent === name);
await window.snodoViews.now(container);
const alphaBefore = projectNode("alpha");
const expander = all(alphaBefore).find((node) => classesOf(node).includes("now-expand"));
const opened = { expanded: expander.getAttribute("aria-expanded") };
click(expander);
const afterClick = {
  expanded: expander.getAttribute("aria-expanded"),
  planVisible: all(container).some((node) => classesOf(node).includes("now-plan") && textOf(node).includes("plan-one") && visible(node)),
};
round = 2;
fakeNow = base + 10000;
await window.snodoViews.now(container);
const alphaAfter = projectNode("alpha");
const expanderAfter = all(alphaAfter).find((node) => classesOf(node).includes("now-expand"));
console.log(JSON.stringify({
  opened,
  afterClick,
  after: {
    expanded: expanderAfter.getAttribute("aria-expanded"),
    planVisible: all(container).some((node) => classesOf(node).includes("now-plan") && textOf(node).includes("plan-two") && visible(node)),
    oldPlanGone: !textOf(container).includes("plan-one"),
  },
  calls,
}));
""", {"projects": projects, "payloads": payloads})

    assert rendered["opened"] == {"expanded": "false"}
    assert rendered["afterClick"] == {"expanded": "true", "planVisible": True}
    assert rendered["after"]["expanded"] == "true"
    assert rendered["after"]["planVisible"] is True
    assert rendered["after"]["oldPlanGone"] is True
    assert rendered["calls"] == ["alpha", "beta", "alpha"]


def test_changing_to_one_project_hides_answers_that_were_still_on_their_way() -> None:
    projects = [
        {"name": "alpha", "path": "/work/alpha", "current": True},
        {"name": "beta", "path": "/work/beta", "current": False},
        {"name": "gamma", "path": "/work/gamma", "current": False},
    ]
    old_payloads = {
        name: _payload(name, plans=[_plan("old-plan")], counters=_counters(plans=1, tasks=1))
        for name in ("alpha", "beta", "gamma")
    }
    single_alpha = _payload(
        "alpha",
        plans=[_plan("single-plan")],
        counters=_counters(plans=1, tasks=1),
    )
    rendered = _run(r"""
const PROJECTS = DATA.projects;
const OLD = DATA.old;
const SINGLE = DATA.single;
const pending = [];
global.fetch = (url) => {
  const raw = String(url);
  const value = decodeURIComponent(raw.split("project=")[1] || "");
  let respond;
  const promise = new Promise((resolve) => {
    respond = (payload) => resolve({ ok: true, json: async () => payload });
  });
  pending.push({ url: raw, value, respond });
  return promise;
};
let all = true;
let query = "";
window.snodoProject = {
  isAll: () => all,
  query: () => query,
  chosen: () => (all ? "" : "alpha"),
  load: async () => PROJECTS,
};
const container = new Node("main");
const allDone = window.snodoViews.now(container);
await flush();
const allRequests = pending.map((item) => item.value);
all = false;
query = "project=alpha";
const singleDone = window.snodoViews.now(container);
await flush();
const singleRequest = pending[pending.length - 1];
singleRequest.respond(SINGLE);
await flush();
const singleText = textOf(container);
for (const item of pending.slice(0, allRequests.length)) item.respond(OLD[item.value]);
await flush();
await Promise.all([allDone, singleDone]);
const afterText = textOf(container);
console.log(JSON.stringify({
  allRequests,
  singleUrl: singleRequest.url,
  duringSingle: {
    singleShown: singleText.includes("single-plan"),
    oldShown: singleText.includes("old-plan"),
  },
  afterOldAnswers: {
    singleShown: afterText.includes("single-plan"),
    oldShown: afterText.includes("old-plan"),
  },
  totalRequests: pending.length,
}));
""", {"projects": projects, "old": old_payloads, "single": single_alpha})

    assert rendered["allRequests"] == ["alpha", "beta", "gamma"]
    assert rendered["singleUrl"] == "/api/now?project=alpha"
    assert rendered["duringSingle"] == {"singleShown": True, "oldShown": False}
    assert rendered["afterOldAnswers"] == {"singleShown": True, "oldShown": False}
    assert rendered["totalRequests"] == 4


def test_active_projects_refresh_every_ten_seconds_and_idle_ones_every_minute() -> None:
    projects = [
        {"name": "active-a", "path": "/work/active-a", "current": False},
        {"name": "idle-b", "path": "/work/idle-b", "current": False},
        {"name": "active-c", "path": "/work/active-c", "current": False},
    ]
    payloads = {
        "active-a": _payload("active-a", last_activity_at="2026-12-31T11:55:00+00:00"),
        "idle-b": _payload("idle-b", last_activity_at="2026-12-31T09:00:00+00:00"),
        "active-c": _payload("active-c", last_activity_at="2026-12-31T11:30:00+00:00"),
    }
    rendered = _run(r"""
const PROJECTS = DATA.projects;
const PAYLOADS = DATA.payloads;
const base = Date.parse("2026-12-31T12:00:00+00:00");
let fakeNow = base;
Date.now = () => fakeNow;
const requests = [];
global.fetch = async (url) => {
  const value = decodeURIComponent(String(url).split("project=")[1]);
  requests.push(value);
  return { ok: true, json: async () => PAYLOADS[value] };
};
window.snodoProject = {
  isAll: () => true,
  query: () => "",
  chosen: () => "",
  load: async () => PROJECTS,
};
const container = new Node("main");
await window.snodoViews.now(container);
const initial = requests.splice(0);
const at = async (milliseconds) => {
  fakeNow = base + milliseconds;
  const start = requests.length;
  await window.snodoViews.now(container);
  return requests.slice(start);
};
const at9 = await at(9000);
const at10 = await at(10000);
const at20 = await at(20000);
const at50 = await at(50000);
const at59 = await at(59000);
const at60 = await at(60000);
console.log(JSON.stringify({ initial, at9, at10, at20, at50, at59, at60 }));
""", {"projects": projects, "payloads": payloads})

    assert rendered["initial"] == ["active-a", "idle-b", "active-c"]
    assert rendered["at9"] == []
    assert rendered["at10"] == ["active-a", "active-c"]
    assert rendered["at20"] == ["active-a", "active-c"]
    assert rendered["at50"] == ["active-a", "active-c"]
    assert rendered["at59"] == []
    assert rendered["at60"] == ["active-a", "idle-b", "active-c"]


def test_no_project_is_asked_twice_while_its_answer_is_still_missing() -> None:
    projects = [
        {"name": "alpha", "path": "/work/alpha", "current": False},
        {"name": "beta", "path": "/work/beta", "current": False},
    ]
    payloads = {
        "alpha": _payload("alpha", last_activity_at="2026-12-31T11:55:00+00:00"),
        "beta": _payload("beta", last_activity_at="2026-12-31T11:55:00+00:00"),
    }
    rendered = _run(r"""
const PROJECTS = DATA.projects;
const PAYLOADS = DATA.payloads;
const base = Date.parse("2026-12-31T12:00:00+00:00");
let fakeNow = base;
Date.now = () => fakeNow;
const pending = [];
let deferred = false;
global.fetch = (url) => {
  const value = decodeURIComponent(String(url).split("project=")[1]);
  if (!deferred) return Promise.resolve({ ok: true, json: async () => PAYLOADS[value] });
  let respond;
  const promise = new Promise((resolve) => {
    respond = () => resolve({ ok: true, json: async () => PAYLOADS[value] });
  });
  pending.push({ value, respond });
  return promise;
};
window.snodoProject = {
  isAll: () => true,
  query: () => "",
  chosen: () => "",
  load: async () => PROJECTS,
};
const container = new Node("main");
await window.snodoViews.now(container);
deferred = true;
fakeNow = base + 10000;
const first = window.snodoViews.now(container);
await flush();
const second = window.snodoViews.now(container);
await flush();
const during = pending.map((item) => item.value);
for (const item of pending) item.respond();
await Promise.all([first, second]);
console.log(JSON.stringify({ during, total: pending.length }));
""", {"projects": projects, "payloads": payloads})

    assert rendered["during"] == ["alpha", "beta"]
    assert rendered["total"] == 2


def test_requests_stopped_tickets_and_waiting_entries_name_their_project() -> None:
    payloads = {
        "alpha": _payload(
            "alpha",
            last_activity_at="2026-12-31T11:55:00+00:00",
            outside_plan=[{
                "task_id": "alpha-task",
                "status": "failed",
                "job": None,
                "elapsed_seconds": 60,
                "stop_label": "Needs you",
                "seconds_since_stop": 120,
            }],
            requests=[{
                "id": "req_alpha",
                "text": "Please check alpha",
                "asked_by": "orchestrator",
                "asked_at": "2026-12-31T11:50:00+00:00",
                "command": "snodo status",
            }],
            waiting=[{"kind": "not_in_main", "project": "alpha", "plan": "release"}],
        ),
        "beta": _payload(
            "beta",
            last_activity_at="2026-12-31T11:55:00+00:00",
            waiting=[{"kind": "uncommitted", "project": "beta", "files": ["note.txt"]}],
        ),
    }
    projects = [
        {"name": "alpha", "path": "/work/alpha", "current": False},
        {"name": "beta", "path": "/work/beta", "current": False},
    ]
    rendered = _run(r"""
const PROJECTS = DATA.projects;
const PAYLOADS = DATA.payloads;
global.fetch = async (url) => {
  const value = decodeURIComponent(String(url).split("project=")[1]);
  return { ok: true, json: async () => PAYLOADS[value] };
};
window.snodoProject = {
  isAll: () => true,
  query: () => "",
  chosen: () => "",
  load: async () => PROJECTS,
};
const container = new Node("main");
await window.snodoViews.now(container);
const nodes = all(container);
const requestProjects = nodes.filter((node) => classesOf(node).includes("now-request-project")).map((node) => node.textContent);
const strip = nodes.find((node) => classesOf(node).includes("now-attention-strip"));
const waiting = nodes.filter((node) => classesOf(node).includes("now-waiting-entry")).map((node) => textOf(node));
console.log(JSON.stringify({ requestProjects, strip: strip ? textOf(strip) : [], waiting, text: textOf(container) }));
""", {"projects": projects, "payloads": payloads})

    assert rendered["requestProjects"] == ["alpha"]
    assert any("alpha-task" in line and "alpha" in line for line in rendered["strip"])
    assert any("alpha" in " ".join(entry) and "release" in " ".join(entry) for entry in rendered["waiting"])
    assert any("beta" in " ".join(entry) and "files differ" in " ".join(entry) for entry in rendered["waiting"])


def test_duplicate_folder_names_use_the_project_path_for_links_graph_and_ticket_panel() -> None:
    projects = [
        {"name": "shop", "path": "/one/shop", "current": False},
        {"name": "shop", "path": "/two/shop", "current": True},
    ]
    payloads = {
        "/one/shop": _payload("shop", plans=[_plan("one-plan")], counters=_counters(plans=1, tasks=1, by_status={"in_progress": 1})),
        "/two/shop": _payload("shop", plans=[_plan("two-plan")], counters=_counters(plans=1, tasks=1, by_status={"in_progress": 1})),
    }
    rendered = _run(r"""
const PROJECTS = DATA.projects;
const PAYLOADS = DATA.payloads;
const opened = [];
const fetchCalls = [];
window.snodoPlan = { mount() {}, liveModal: { open(options) { opened.push(options); } } };
global.fetch = async (url) => {
  const raw = String(url);
  fetchCalls.push(raw);
  if (raw.startsWith("/api/now/spec")) return { ok: true, json: async () => ({ markdown: "Spec" }) };
  const value = decodeURIComponent(raw.split("project=")[1]);
  return { ok: true, json: async () => PAYLOADS[value] };
};
window.snodoProject = {
  isAll: () => true,
  query: () => "",
  chosen: () => "",
  load: async () => PROJECTS,
};
const container = new Node("main");
await window.snodoViews.now(container);
const rows = all(container).filter((node) => classesOf(node).includes("now-project") && !classesOf(node).includes("now-fleet"));
const second = rows[1];
const expander = all(second).find((node) => classesOf(node).includes("now-expand"));
click(expander);
const links = all(container).filter((node) => classesOf(node).includes("now-plan-open")).map((node) => node.href);
const graph = all(container).find((node) => classesOf(node).includes("now-plan-graph"));
await click(graph);
const task = all(container).find((node) => classesOf(node).includes("now-task-button"));
click(task);
await flush();
const panel = all(container).find((node) => classesOf(node).includes("now-task-panel"));
console.log(JSON.stringify({
  fetchCalls,
  links,
  opened,
  panel: panel ? textOf(panel) : [],
}));
""", {"projects": projects, "payloads": payloads})

    assert rendered["fetchCalls"][0] == "/api/now?project=%2Ftwo%2Fshop"
    assert set(rendered["fetchCalls"][:2]) == {
        "/api/now?project=%2Ftwo%2Fshop",
        "/api/now?project=%2Fone%2Fshop",
    }
    assert any("%2Ftwo%2Fshop" in link and "two-plan" in link for link in rendered["links"])
    assert any("%2Fone%2Fshop" in link and "one-plan" in link for link in rendered["links"])
    assert rendered["opened"] == [{"project": "/two/shop", "plan": "two-plan"}]
    assert any("%2Ftwo%2Fshop" in call for call in rendered["fetchCalls"] if call.startswith("/api/now/spec"))
    assert any("shop" in line for line in rendered["panel"])


def test_now_all_asks_for_nothing_when_hidden_and_refetches_at_once_on_return() -> None:
    projects = [
        {"name": "alpha", "path": "/work/alpha", "current": False},
        {"name": "beta", "path": "/work/beta", "current": False},
    ]
    payloads = {
        "alpha": _payload(
            "alpha",
            last_activity_at="2026-12-31T11:55:00+00:00",
            plans=[_plan("alpha-plan")],
            counters=_counters(plans=1, tasks=1, by_status={"in_progress": 1}),
        ),
        "beta": _payload(
            "beta",
            last_activity_at="2026-12-31T11:55:00+00:00",
            plans=[_plan("beta-plan")],
            counters=_counters(plans=1, tasks=1, by_status={"in_progress": 1}),
        ),
    }
    rendered = _run(r"""
const PROJECTS = DATA.projects;
const PAYLOADS = DATA.payloads;
const base = Date.parse("2026-12-31T12:00:00+00:00");
let fakeNow = base;
Date.now = () => fakeNow;
const requests = [];
global.fetch = async (url) => {
  const value = decodeURIComponent(String(url).split("project=")[1]);
  requests.push(value);
  return { ok: true, json: async () => PAYLOADS[value] };
};
let nextTimer = 1;
const timers = new Map();
window.setTimeout = (callback, delay) => {
  const id = nextTimer += 1;
  timers.set(id, { callback, delay });
  return id;
};
window.clearTimeout = (id) => { timers.delete(id); };
window.snodoProject = {
  isAll: () => true,
  query: () => "",
  chosen: () => "",
  load: async () => PROJECTS,
};
const container = new Node("main");
await window.snodoViews.now(container);
const initial = requests.splice(0);
const projectRows = () => all(container).filter((node) =>
  classesOf(node).includes("now-project") && !classesOf(node).includes("now-fleet"));
const alphaRow = () => projectRows().find((node) =>
  (all(node).find((item) => classesOf(item).includes("now-project-name")) || {}).textContent === "alpha");
const expander = all(alphaRow()).find((node) => classesOf(node).includes("now-expand"));
click(expander);
const opened = expander.getAttribute("aria-expanded");
// Another dashboard page is in view, so the Now container is hidden.
container.hidden = true;
fakeNow = base + 10000;
for (const timer of [...timers.values()]) {
  timers.clear();
  timer.callback();
  await flush();
}
const whileAway = requests.splice(0);
fakeNow = base + 15000;
await window.snodoViews.now(container);
const whileAwayCall = requests.splice(0);
// Coming back asks at once rather than waiting for the next timer tick.
container.hidden = false;
await window.snodoViews.now(container);
const onReturn = requests.splice(0);
const expanderAfter = all(alphaRow()).find((node) => classesOf(node).includes("now-expand"));
const rowStayedOpen = expanderAfter.getAttribute("aria-expanded");
// A hidden browser tab also stays quiet until it is shown again.
document.hidden = true;
document.visibilityState = "hidden";
document.dispatch("visibilitychange");
fakeNow = base + 20000;
await window.snodoViews.now(container);
const whileTabHidden = requests.splice(0);
document.hidden = false;
document.visibilityState = "visible";
document.dispatch("visibilitychange");
await flush();
const onTabReturn = requests.splice(0);
console.log(JSON.stringify({
  initial,
  opened,
  whileAway,
  whileAwayCall,
  onReturn,
  rowStayedOpen,
  whileTabHidden,
  onTabReturn,
}));
""", {"projects": projects, "payloads": payloads})

    assert rendered["initial"] == ["alpha", "beta"]
    assert rendered["opened"] == "true"
    assert rendered["whileAway"] == []
    assert rendered["whileAwayCall"] == []
    assert rendered["onReturn"] == ["alpha", "beta"]
    assert rendered["rowStayedOpen"] == "true"
    assert rendered["whileTabHidden"] == []
    assert rendered["onTabReturn"] == ["alpha", "beta"]


def test_one_plan_wave_task_and_commit_are_written_in_the_singular() -> None:
    projects = [{"name": "alpha", "path": "/work/alpha", "current": False}]
    payload = _payload(
        "alpha",
        plans=[_plan("only-plan")],
        counters=_counters(
            active=1,
            plans=1,
            waves=1,
            tasks=1,
            by_status={"in_progress": 1},
            commits=1,
        ),
    )
    rendered = _run(r"""
const PROJECTS = DATA.projects;
const PAYLOAD = DATA.payload;
window.snodoProject = {
  isAll: () => true,
  query: () => "",
  chosen: () => "",
  load: async () => PROJECTS,
};
global.fetch = async (url) => {
  const value = decodeURIComponent(String(url).split("project=")[1]);
  return { ok: true, json: async () => PAYLOAD[value] };
};
const container = new Node("main");
await window.snodoViews.now(container);
console.log(JSON.stringify({ text: textOf(container) }));
""", {"projects": projects, "payload": {"alpha": payload}})
    all_projects = " | ".join(rendered["text"])

    assert "1 plan" in all_projects
    assert "1 wave" in all_projects
    assert "1 task" in all_projects
    assert "1 commit" in all_projects
    for plural in ("1 plans", "1 waves", "1 tasks", "1 commits"):
        assert plural not in all_projects

    single = _run(r"""
const PAYLOAD = DATA.payload;
window.snodoProject = {
  isAll: () => false,
  query: () => "project=alpha",
  chosen: () => "alpha",
  load: async () => [],
};
global.fetch = async () => ({ ok: true, json: async () => PAYLOAD });
const container = new Node("main");
await window.snodoViews.now(container);
console.log(JSON.stringify({ text: textOf(container) }));
""", {"payload": payload})
    one_project = " | ".join(single["text"])

    assert "1 plan" in one_project
    assert "1 task" in one_project
    for plural in ("1 plans", "1 waves", "1 tasks", "1 commits"):
        assert plural not in one_project


def test_all_projects_tiles_fill_their_lines() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    css = (SCRIPT.parent / "now.css").read_text(encoding="utf-8")

    assert '"now-counts now-counts-all"' in script
    assert "@media (min-width: 1280px)" in css
    assert ".now-counts-all { grid-template-columns: repeat(7, minmax(0, 1fr)); }" in css
    assert "@media (min-width: 561px) and (max-width: 1279px)" in css
    assert ".now-counts-all { grid-template-columns: repeat(4, minmax(0, 1fr)); }" in css
    assert ".now-counts-all { grid-template-columns: repeat(2, minmax(0, 1fr)); }" in css
