"""Run the Now page code to check the Reviews card and a running review line."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "now.js"


def _render(payload: dict) -> dict:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Now rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    harness = r"""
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
  const classes = (item) => String(item.className || "").split(/\s+/).filter(Boolean);
  const cards = nodes.filter((item) => classes(item).includes("now-count")).map((item) => ({
    text: all(item).map((child) => child.textContent).filter(Boolean),
  }));
  const reviewNodes = nodes.filter((item) => classes(item).includes("now-review"));
  console.log(JSON.stringify({
    text: nodes.map((item) => item.textContent).filter(Boolean),
    cards,
    reviews: reviewNodes.map((item) => ({
      text: all(item).map((child) => child.textContent).filter(Boolean),
      tags: all(item).map((child) => child.tagName),
      classes: all(item).flatMap(classes),
    })),
  }));
})();
"""
    script = f"const PAYLOAD = {json.dumps(payload)};\n{harness}"
    result = subprocess.run(
        [node, "-e", script, source], check=True, capture_output=True, text=True
    )
    return json.loads(result.stdout)


def _payload(*, reviews: dict | None, project_reviews: list[dict]) -> dict:
    return {
        "window_hours": 24,
        "generated_at": "2026-12-31T12:00:00+00:00",
        "counters": {
            "projects_active": 1,
            "plans": 0,
            "queues": 0,
            "waves": 0,
            "tasks": {"count": 0, "by_status": {}},
            "recons": {"count": 0, "running": 0, "completed": 0},
            "reviews": reviews,
            "commits": 0,
        },
        "projects": [{
            "name": "project",
            "liveness": "working",
            "last_activity_at": None,
            "plans": [],
            "outside_plan": [],
            "reviews": project_reviews,
        }],
        "waiting": [],
    }


def test_page_shows_reviews_card_and_running_review_line() -> None:
    rendered = _render(_payload(
        reviews={"count": 3, "running": 1, "completed": 2},
        project_reviews=[{
            "id": "review_abc",
            "base": "abc1234",
            "head": "def5678",
            "models": [
                {"model": "model-a", "steps": 2, "answered": True},
                {"model": "model-b", "steps": 1, "answered": False},
            ],
            "elapsed_seconds": 125,
            "ci": True,
        }],
    ))

    assert "Reviews" in rendered["text"]
    assert "Running 1 · Completed 2" in rendered["text"]
    card = next(card for card in rendered["cards"] if "Reviews" in card["text"])
    assert "3" in card["text"]
    review = rendered["reviews"][0]
    assert "Review" in review["text"]
    assert "abc1234..def5678" in review["text"]
    assert any("model-a" in entry for entry in review["text"])
    assert any("model-b" in entry for entry in review["text"])
    assert any("2 steps" in entry for entry in review["text"])
    assert "2m" in review["text"]
    assert "CI" in review["text"]
    assert "button" not in review["tags"]
    assert "now-plan-graph" not in review["classes"]


def test_page_shows_pull_request_comparison_on_review_line() -> None:
    rendered = _render(_payload(
        reviews={"count": 1, "running": 1, "completed": 0},
        project_reviews=[{
            "id": "review_pr",
            "pull_request": 2643,
            "models": [{"model": "model-a", "steps": 0, "answered": False}],
            "elapsed_seconds": 30,
            "ci": False,
        }],
    ))

    review = rendered["reviews"][0]
    assert "PR #2643" in review["text"]
    assert "0m" in review["text"]


def test_page_shows_unavailable_reviews_card_with_the_rest() -> None:
    rendered = _render(_payload(reviews=None, project_reviews=[]))

    card = next(card for card in rendered["cards"] if "Reviews" in card["text"])
    assert "—" in card["text"]
    assert "unavailable" in card["text"]
    assert "Recons" in rendered["text"]
    assert "project" in rendered["text"]
    assert rendered["reviews"] == []
