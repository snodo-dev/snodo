from pathlib import Path
import os
import re
import shutil
import subprocess

import pytest


STATIC = Path(__file__).parents[2] / "snodo" / "web" / "static"


def test_mail_view_is_read_only_and_renders_text() -> None:
    script = (STATIC / "mail.js").read_text(encoding="utf-8")

    assert "window.snodoViews.mail = async function" in script
    assert "fetch(`/api/mail${projectQuery()}`)" in script
    assert "window.snodoProject" in script
    assert 'typeof project.query === "function"' in script
    assert len(re.findall(r"\bfetch\s*\(", script)) == 1
    assert not re.search(r"\bmethod\s*:", script)
    assert "innerHTML" not in script
    assert "outerHTML" not in script
    assert "insertAdjacentHTML" not in script
    assert "textContent = text" in script
    assert 'document.createElement(tag)' in script


def test_mail_view_requests_the_chosen_project_names_both_projects_and_has_empty_sentence() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    script = STATIC / "mail.js"
    program = r'''
const assert = require("node:assert/strict");
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.className = ""; this.textContent = ""; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this[name] = value; }
  querySelector() { return null; }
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
let payload = {
  notice: "",
  orchestrators: [],
  threads: [{
    participants: ["Alice"],
    last_message_at: "2026-01-02T12:00:00Z",
    unread: 0,
    messages: [{
      from: {id: "a", name: "Alice", project_name: "alpha"},
      to_project_name: "beta",
      sent_at: "2026-01-02T12:00:00Z",
      text: "hello",
    }],
  }],
};
global.fetch = async url => {
  urls.push(String(url));
  return {ok: true, json: async () => payload};
};
require(process.argv[1]);
const all = item => [item, ...((item && item.children) || []).flatMap(all)];
(async () => {
  const container = new Node("main");
  await window.snodoViews.mail(container);
  assert.deepEqual(urls, ["/api/mail?project=alpha"]);
  const text = all(container).map(n => String(n.textContent || "")).join(" ");
  assert.ok(text.includes("Alice"));
  assert.ok(text.includes("alpha"));
  assert.ok(text.includes("beta"));

  payload = {notice: "", orchestrators: [], threads: []};
  await window.snodoViews.mail(container);
  const sentences = all(container).filter(n => n.tag === "p" && n.className === "view-message");
  assert.deepEqual(sentences.map(n => n.textContent), ["No mail for this project."]);

  delete window.snodoProject;
  await window.snodoViews.mail(container);
  assert.equal(urls.at(-1), "/api/mail");
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
    subprocess.run(
        [node, "-e", program, str(script)],
        check=True,
        env={**os.environ, "TZ": "UTC"},
    )


def test_mail_stylesheet_exists() -> None:
    assert (STATIC / "mail.css").is_file()


def test_mail_empty_sentence_depends_on_all_projects_choice() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    script = STATIC / "mail.js"
    program = r'''
const assert = require("node:assert/strict");
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; this.className = ""; this.textContent = ""; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this[name] = value; }
  querySelector() { return null; }
}
const all = item => [item, ...((item && item.children) || []).flatMap(all)];
let isAll = false;
global.window = {
  snodoViews: {},
  snodoProject: { query: () => "", isAll: () => isAll },
};
global.document = {
  createElement: tag => new Node(tag),
  createDocumentFragment: () => new Node("fragment"),
};
global.fetch = async () => ({ ok: true, json: async () => ({ notice: "", orchestrators: [], threads: [] }) });
require(process.argv[1]);
(async () => {
  const container = new Node("main");
  await window.snodoViews.mail(container);
  let sentences = all(container).filter(n => n.tag === "p" && n.className === "view-message");
  assert.deepEqual(sentences.map(n => n.textContent), ["No mail for this project."]);

  isAll = true;
  await window.snodoViews.mail(container);
  sentences = all(container).filter(n => n.tag === "p" && n.className === "view-message");
  assert.deepEqual(sentences.map(n => n.textContent), ["No mail in any project."]);
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
    subprocess.run(
        [node, "-e", program, str(script)],
        check=True,
        env={**os.environ, "TZ": "UTC"},
    )
