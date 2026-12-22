import shutil
import subprocess
from pathlib import Path

import pytest


SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "mail.js"


def test_mail_markdown_and_plan_chips() -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is not installed")
    program = r'''
const assert = require("node:assert/strict");
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.dataset = {}; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
}
global.window = {};
global.document = {
  createElement: tag => new Node(tag),
  createDocumentFragment: () => new Node("fragment"),
};
let calls = 0;
const messages = [
  {text: "**hello** <script>", plan: "Plan A", task: null},
  {text: "second", plan: "Plan B", task: "Task 1"},
  {text: "third", plan: null, task: "ignored"},
];
global.fetch = async url => {
  assert.equal(url, "/api/mail");
  calls++;
  return {ok: true, json: async () => ({threads: [{messages}]})};
};
require(process.argv[1]);
function find(node, className) {
  return [ ...(node.className === className ? [node] : []),
    ...node.children.flatMap(child => find(child, className)) ];
}
async function render() {
  const container = new Node("container");
  await window.snodoViews.mail(container);
  return find(container, "mail-bubble");
}
(async () => {
  const sources = [];
  window.snodoMarkdown = {render(source) {
    sources.push(source);
    const result = new Node("rendered");
    result.textContent = source;
    return result;
  }};
  const bubbles = await render();
  assert.deepEqual(sources, messages.map(m => m.text));
  assert.equal(find(bubbles[0], "mail-text")[0].tag, "div");
  assert.equal(find(bubbles[0], "mail-text")[0].children[0].tag, "rendered");
  assert.equal(bubbles[0].children[0].className, "mail-chip");
  assert.equal(bubbles[0].children[0].textContent, "Plan A");
  assert.equal(bubbles[1].children[0].textContent, "Plan B · Task 1");
  assert.equal(find(bubbles[2], "mail-chip").length, 0);
  delete window.snodoMarkdown;
  const fallback = await render();
  assert.equal(find(fallback[0], "mail-text")[0].tag, "p");
  assert.equal(find(fallback[0], "mail-text")[0].textContent, messages[0].text);
  window.snodoMarkdown = {render() { throw new Error("failure"); }};
  const failed = await render();
  assert.equal(find(failed[0], "mail-text")[0].tag, "p");
  assert.equal(find(failed[0], "mail-text")[0].textContent, messages[0].text);
  assert.equal(calls, 3);
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
    subprocess.run([node, "-e", program, str(SCRIPT)], check=True)
