import os
from pathlib import Path
import shutil
import subprocess

import pytest


SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "mail.js"


def test_mail_chat_rows() -> None:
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
global.fetch = async url => {
  assert.equal(url, "/api/mail");
  calls++;
  return {ok: true, json: async () => ({threads: [{participants: ["Alice", "Bob", "Cara"], messages: [
    {from: {name: "Cara"}, sent_at: "2026-01-02T12:00:00Z", text: "third"},
    {from: {id: "a", name: "Alice"}, sent_at: "2026-01-01T12:00:00Z", text: "<hello>"},
    {from: {id: "b", name: "Bob"}, sent_at: "2026-01-01T13:00:00Z", text: "second"},
    {from: {id: "a", name: "Alice"}, sent_at: "2026-01-02T13:00:00Z", text: "again"},
  ]}]})};
};
require(process.argv[1]);
(async () => {
  const container = new Node("container");
  await window.snodoViews.mail(container);
  assert.equal(calls, 1);
  const fragment = container.children[0];
  const styles = fragment.children.find(n => n.tag === "style").textContent;
  assert.match(styles, /\.mail-left\s*\{[^}]*justify-content:\s*flex-start/);
  assert.match(styles, /\.mail-right\s*\{[^}]*justify-content:\s*flex-end/);
  assert.match(styles, /\.mail-bubble\s*\{[^}]*border-radius:/);
  assert.match(styles, /\.mail-day\s*\{[^}]*text-align:\s*center/);
  const section = fragment.children.find(n => n.children.some(c => c.tag === "article"));
  const card = section.children.find(n => n.tag === "article");
  const rows = card.children.filter(n => n.className?.includes("mail-row"));
  assert.deepEqual(rows.map(n => n.className), ["mail-row mail-left", "mail-row mail-right", "mail-row mail-right", "mail-row mail-left"]);
  assert.deepEqual(rows.map(n => n.dataset.sender), ["0", "1", "2", "0"]);
  assert.equal(rows[0].children[0].className, "mail-bubble");
  assert.deepEqual(rows[0].children[0].children.map(n => n.className), ["mail-sender", "mail-text", "mail-meta"]);
  assert.equal(rows[0].children[0].children[1].textContent, "<hello>");
  const dividers = card.children.filter(n => n.className === "mail-day");
  assert.equal(dividers.length, 1);
  assert.equal(dividers[0].textContent, new Date("2026-01-02T12:00:00Z").toDateString());
  assert.equal(card.children.indexOf(dividers[0]) + 1, card.children.indexOf(rows[2]));
})().catch(error => { console.error(error); process.exitCode = 1; });
'''
    subprocess.run(
        [node, "-e", program, str(SCRIPT)],
        check=True,
        env={**os.environ, "TZ": "UTC"},
    )


def test_mail_chat_never_uses_html_insertion() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    assert all(name not in script for name in ("innerHTML", "outerHTML", "insertAdjacentHTML"))
