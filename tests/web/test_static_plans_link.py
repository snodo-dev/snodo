"""Run the Plans page code with the chosen project."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "plans.js"

HARNESS = r"""
const assert = require("node:assert/strict");
class Node {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.dataset = {};
    this.className = "";
    this.textContent = "";
    this.attributes = {};
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  querySelector() { return null; }
  remove() {}
}
function all(node) {
  return [node, ...((node && node.children) || []).flatMap(all)];
}
global.window = { snodoViews: {} };
global.document = {
  createElement: (tag) => new Node(tag),
  createDocumentFragment: () => new Node("fragment"),
};
const urls = [];
const payload = [{
  project: "shop",
  name: "Plan A",
  intent: "Do A",
  tasks_total: 1,
  tasks_completed: 0,
  running: false,
  delivery: null,
  updated_at: null,
}];
global.fetch = async (url) => {
  urls.push(String(url));
  return { ok: true, json: async () => payload };
};
require(process.argv[1]);
"""


def _run(body: str) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the Plans page"
    script = (
        HARNESS
        + "\n(async () => {\n"
        + body
        + "\n})().catch((error) => { console.error(error); process.exitCode = 1; });\n"
    )
    result = subprocess.run(
        [node, "-e", script, str(SCRIPT)], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


def test_two_projects_with_the_same_folder_name_link_to_the_chosen_path() -> None:
    projects = [
        {"name": "shop", "path": "/one/shop"},
        {"name": "shop", "path": "/two work/shop"},
    ]
    chosen = projects[1]["path"]
    body = f"""
const projects = {json.dumps(projects)};
window.snodoProject = {{
  chosen: () => projects[1].path,
  query: () => `project=${{encodeURIComponent(projects[1].path)}}`,
}};
const container = new Node("main");
await window.snodoViews.plans(container);
const link = all(container).find((node) => node.tag === "a");
const expectedProject = encodeURIComponent({json.dumps(chosen)});
assert.equal(urls[0], `/api/plans?project=${{expectedProject}}`);
assert.equal(link.textContent, "Plan A");
assert.equal(link.href, `#/plan?project=${{expectedProject}}&plan=Plan%20A`);
const params = new URLSearchParams(link.href.split("?")[1]);
assert.equal(params.get("project"), {json.dumps(chosen)});
"""
    _run(body)


def test_one_project_links_with_its_folder_name() -> None:
    body = r"""
window.snodoProject = {
  chosen: () => "shop",
  query: () => "project=shop",
};
const container = new Node("main");
await window.snodoViews.plans(container);
const link = all(container).find((node) => node.tag === "a");
assert.equal(urls[0], "/api/plans?project=shop");
assert.equal(link.textContent, "Plan A");
assert.equal(link.href, "#/plan?project=shop&plan=Plan%20A");
"""
    _run(body)


def test_missing_project_choice_links_with_the_folder_name() -> None:
    body = r"""
delete window.snodoProject;
const container = new Node("main");
await window.snodoViews.plans(container);
const link = all(container).find((node) => node.tag === "a");
assert.equal(urls[0], "/api/plans");
assert.equal(link.textContent, "Plan A");
assert.equal(link.href, "#/plan?project=shop&plan=Plan%20A");
"""
    _run(body)


def test_empty_project_choice_links_with_the_folder_name() -> None:
    body = r"""
window.snodoProject = {
  chosen: () => "",
  query: () => "",
};
const container = new Node("main");
await window.snodoViews.plans(container);
const link = all(container).find((node) => node.tag === "a");
assert.equal(urls[0], "/api/plans");
assert.equal(link.href, "#/plan?project=shop&plan=Plan%20A");
"""
    _run(body)


def test_plan_names_link_to_encoded_graph_url() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert 'element(plan.name ? "a" : "span", plan.name || "", "plans-name")' in source
    assert 'if (plan.name) {' in source
    assert (
        '#/plan?project=${encodeURIComponent(chosenProject(plan.project || ""))}'
        '&plan=${encodeURIComponent(plan.name)}' in source
    )
    assert 'name.href = `#/plan?' in source
    assert '/api/plans${projectQuery()}' in source
    assert 'if (plan.intent) name.title = plan.intent;' in source
    assert 'textContent' in source
    assert 'innerHTML' not in source


def test_plan_delivery_labels_are_unchanged() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    for label in ('running', 'in main', 'not in main', 'no branch on record'):
        assert f'delivery = "{label}";' in source
