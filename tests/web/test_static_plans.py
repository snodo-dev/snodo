from pathlib import Path
import os
import shutil
import subprocess

import pytest


SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "plans.js"


def test_plans_view_registers_fetches_and_uses_safe_dom() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "window.snodoViews.plans" in source
    assert "fetch(`/api/plans${projectQuery()}`)" in source
    assert "window.snodoProject" in source
    assert 'typeof project.query === "function"' in source
    assert "innerHTML" not in source
    assert "insertAdjacentHTML" not in source
    assert "textContent" in source


def test_plans_view_shows_delivery_labels_and_handles_fetch_failure() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert '"not in main"' in source
    assert '"no branch on record"' in source
    assert "catch (_)" in source
    assert "The plans dashboard could not be reached." in source


def test_plans_view_has_no_project_filter_or_project_column() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "plans-filter" not in source
    assert "plans-filter-select" not in source
    assert "plans-project" not in source
    assert '["Plan", "Tasks", "Progress", "Delivery", "Updated"]' in source


def test_plans_view_requests_the_chosen_project_and_shows_empty_sentence() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    program = r'''
const assert = require("node:assert/strict");
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.className = ""; this.textContent = ""; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this[name] = value; }
  querySelector() { return null; }
  remove() {}
}
global.window = {
  snodoViews: {},
  snodoProject: { query: () => "project=alpha" },
};
global.document = {
  createElement: tag => new Node(tag),
  createDocumentFragment: () => new Node("fragment"),
};
const urls = [];
let payload = [
  {project: "alpha", name: "Plan A", intent: "Do A", tasks_total: 2, tasks_completed: 1, running: false, delivery: "in_main", updated_at: null},
  {project: "alpha", name: "Plan B", intent: "Do B", tasks_total: 0, tasks_completed: 0, running: true, delivery: null, updated_at: null},
];
global.fetch = async url => {
  urls.push(String(url));
  return {ok: true, json: async () => payload};
};
require(process.argv[1]);
const all = item => [item, ...((item && item.children) || []).flatMap(all)];
(async () => {
  const container = new Node("main");
  await window.snodoViews.plans(container);
  assert.deepEqual(urls, ["/api/plans?project=alpha"]);
  const nodes = all(container);
  const headings = nodes.filter(n => n.tag === "th").map(n => n.textContent);
  assert.deepEqual(headings, ["Plan", "Tasks", "Progress", "Delivery", "Updated"]);
  assert.ok(!nodes.some(n => String(n.className).includes("plans-filter")));
  assert.ok(!nodes.some(n => String(n.className).includes("plans-project")));
  const link = nodes.find(n => n.tag === "a");
  assert.equal(link.href, "#/plan?project=alpha&plan=Plan%20A");

  payload = [];
  await window.snodoViews.plans(container);
  const empty = all(container).filter(n => n.tag === "p");
  assert.deepEqual(empty.map(n => n.textContent), ["No plans for this project."]);

  delete window.snodoProject;
  await window.snodoViews.plans(container);
  assert.equal(urls.at(-1), "/api/plans");
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
    subprocess.run(
        [node, "-e", program, str(SCRIPT)],
        check=True,
        env={**os.environ, "TZ": "UTC"},
    )
