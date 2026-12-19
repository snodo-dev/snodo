"""Static and interaction tests for the editable web dashboard Config view."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

from starlette.testclient import TestClient

from snodo.web.app import create_app


ROOT = Path(__file__).parents[2]
STATIC = ROOT / "snodo" / "web" / "static"
SHELL = STATIC / "index.html"
SCRIPT = STATIC / "config.js"
STYLESHEET = STATIC / "config.css"


def test_shell_lists_config_entry_and_section() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert 'data-view="config" data-hash="#/config">Config</button>' in html
    assert 'id="view-config" aria-label="Config" hidden' in html
    assert '"protocol", "config"]' in html
    assert html.index('data-view="protocol"') < html.index('data-view="config"')


def test_config_assets_are_served() -> None:
    client = TestClient(create_app([]), base_url="http://localhost")

    script = client.get("/static/config.js")
    stylesheet = client.get("/static/config.css")

    assert script.status_code == 200
    assert "window.snodoViews.config" in script.text
    assert stylesheet.status_code == 200
    assert ".config-section" in stylesheet.text


def test_config_view_registers_and_only_reads_the_config_endpoint() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "window.snodoViews.config" in source
    assert 'fetch("/api/config")' in source
    assert source.count("fetch(") == 3
    assert set(re.findall(r'fetch\("([^"]+)"', source)) == {
        "/api/config",
        "/api/config/preview",
        "/api/config/save",
    }
    assert source.count('method: "POST"') == 2
    assert not re.search(r"\b(PUT|DELETE|PATCH)\b", source)
    assert "window.snodoProtocol" not in source
    assert "catch (_)" in source
    assert "The config dashboard could not be reached." in source


def test_config_assets_avoid_inserting_response_text_as_html() -> None:
    script = SCRIPT.read_text(encoding="utf-8")
    stylesheet = STYLESHEET.read_text(encoding="utf-8")

    assert "innerHTML" not in script
    assert "insertAdjacentHTML" not in script
    assert "outerHTML" not in script
    assert "createElement" in script
    assert "textContent" in script
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", stylesheet)
    assert "@import" not in stylesheet
    assert not re.search(r"https?://|url\(", stylesheet, re.IGNORECASE)


def test_config_view_renders_sections_with_text_nodes() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Config rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    harness = r"""
class Node {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.className = "";
    this.textContent = "";
    this.value = "";
    this.type = "";
    this.min = "";
    this.max = "";
    this.name = "";
    this.disabled = false;
    this.listeners = {};
    this.attrs = {};
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  setAttribute(name, value) { this.attrs[name] = value; }
}
global.document = {
  createElement: (tag) => new Node(tag),
  createDocumentFragment: () => new Node("fragment"),
};
global.window = {};
const requested = [];
let payload = {
  available: true,
  etag: "etag-1",
  page_token: "token-1",
  model_selection: {
    configured: true,
    selector: "jev",
    objective: "cost",
    applied_to: ["coder"],
    scorer: "shadow",
  },
  llm: {
    coder: { max_tool_turns: 12, timeout_seconds: 900, silence_timeout_seconds: 120 },
    validator: { max_tool_turns: 3 },
  },
};
let fail = false;
global.fetch = async (url) => {
  requested.push(url);
  if (fail) throw new Error("down");
  return { ok: true, json: async () => payload };
};
eval(process.argv[1]);
const flatten = (item) => [item, ...(item.children || []).flatMap(flatten)];
const render = async (data, shouldFail = false) => {
  payload = data;
  fail = shouldFail;
  const container = new Node("section");
  await window.snodoViews.config(container);
  const nodes = flatten(container);
  return {
    text: nodes.map((item) => item.textContent).filter(Boolean),
    classes: nodes.map((item) => item.className).filter(Boolean),
    values: nodes.filter((item) => item.tagName === "input").map((item) => item.value),
  };
};
(async () => {
  const configured = await render(payload);
  const unconfigured = await render({
    available: true,
    etag: "etag-u",
    page_token: "token-u",
    model_selection: { configured: false },
    llm: { coder: { max_tool_turns: 4 }, validator: { max_tool_turns: 2 } },
  });
  const unavailable = await render({ available: false, reason: "User configuration is unavailable." });
  const failed = await render(payload, true);
  console.log(JSON.stringify({ requested, configured, unconfigured, unavailable, failed }));
})();
"""
    result = subprocess.run(
        [node, "-e", harness, source], check=True, capture_output=True, text=True
    )
    rendered = json.loads(result.stdout)

    assert rendered["requested"] == ["/api/config"] * 4
    configured = rendered["configured"]
    for text in (
        "Model selection",
        "Selector",
        "jev",
        "Objective",
        "cost",
        "Applied to",
        "coder",
        "Scorer",
        "shadow",
        "Coder limits",
        "Max tool turns",
        "Timeout (seconds)",
        "Silence timeout (seconds)",
        "Validator limits",
    ):
        assert text in configured["text"]
    assert configured["values"] == ["12", "900", "120", "3"]
    assert "config-list" in configured["classes"]
    assert "Model selection is not configured." in rendered["unconfigured"]["text"]
    assert "User configuration is unavailable." in rendered["unavailable"]["text"]
    assert "The config dashboard could not be reached." in rendered["failed"]["text"]


def test_config_view_edits_previews_saves_and_discards_limits() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Config rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    harness = r"""
const assert = require('node:assert/strict');
(async () => {
class E {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.className = '';
    this.textContent = '';
    this.value = '';
    this.type = '';
    this.min = '';
    this.max = '';
    this.name = '';
    this.disabled = false;
    this.listeners = {};
    this.attrs = {};
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  setAttribute(name, value) { this.attrs[name] = value; }
  click() { return this.listeners.click?.(); }
}
global.document = {
  createElement: (tag) => new E(tag),
  createDocumentFragment: () => new E('fragment'),
};
global.window = {};
const calls = [];
const queue = [];
global.fetch = async (url, opts = {}) => {
  const call = { url, method: opts.method || 'GET' };
  if (opts.headers !== undefined) call.headers = opts.headers;
  if (opts.body !== undefined) call.body = JSON.parse(opts.body);
  calls.push(call);
  const item = queue.shift();
  if (!item) throw new Error(`unexpected fetch ${url}`);
  if (item.throw) throw item.throw;
  return { ok: item.ok, json: async () => item.body };
};
eval(process.argv[1]);
const all = (node, pred) => [node, ...((node && node.children) || []).flatMap((child) => all(child, pred))].filter(pred);
const find = (node, pred) => all(node, pred)[0] || null;
const inputs = (node) => all(node, (item) => item.tagName === 'input');
const button = (node, label) => find(node, (item) => item.tagName === 'button' && item.textContent === label);
const bar = (node) => find(node, (item) => item.className === 'bar');
const count = (node) => find(bar(node), (item) => item.className === 'pill aut');
const message = (node) => find(bar(node), (item) => item.className === 'dim');
const load = async (payload, shouldThrow = false) => {
  const container = new E('section');
  queue.push(shouldThrow ? { throw: new Error('down') } : { ok: true, body: payload });
  await window.snodoViews.config(container);
  return container;
};
const typeInto = (input, value) => {
  input.value = value;
  input.listeners.input({ target: input });
};
const payload = {
  available: true,
  etag: 'etag-1',
  page_token: 'token-1',
  model_selection: {
    configured: true,
    selector: 'jev',
    objective: 'cost',
    applied_to: ['coder'],
    scorer: 'shadow',
  },
  llm: {
    coder: { max_tool_turns: 12, timeout_seconds: 900, silence_timeout_seconds: 120 },
    validator: { max_tool_turns: 3 },
  },
};
const root = await load(payload);
assert.deepEqual(calls[0], { url: '/api/config', method: 'GET' });
const texts = all(root, (item) => typeof item.textContent === 'string' && item.textContent)
  .map((item) => item.textContent);
for (const expected of [
  'Model selection', 'Selector', 'jev', 'Objective', 'cost', 'Applied to', 'coder',
  'Scorer', 'shadow', 'Coder limits', 'Max tool turns', 'Timeout (seconds)',
  'Silence timeout (seconds)', 'Validator limits',
]) {
  assert.ok(texts.includes(expected), `missing text ${expected}`);
}
let fields = inputs(root);
assert.equal(fields.length, 4);
assert.deepEqual(
  fields.map((input) => [input.name, input.type, input.min, input.max || null, input.value]),
  [
    ['llm.coder.max_tool_turns', 'number', '1', '200', '12'],
    ['llm.coder.timeout_seconds', 'number', '1', null, '900'],
    ['llm.coder.silence_timeout_seconds', 'number', '1', null, '120'],
    ['llm.validator.max_tool_turns', 'number', '1', '200', '3'],
  ],
);
assert.equal(fields[0].attrs.type, 'number');
assert.equal(fields[0].attrs.min, '1');
assert.equal(fields[0].attrs.max, '200');
assert.equal(fields[1].attrs.min, '1');
assert.equal(fields[1].attrs.max, undefined);
const discard = button(root, 'Discard');
const review = button(root, 'Review diff');
const save = button(root, 'Save to config.yml');
assert.deepEqual([discard.disabled, review.disabled, save.disabled], [true, true, true]);
assert.equal(count(root).textContent, '0 changes');
assert.equal(message(root).textContent, 'No unsaved edits.');

const coderMax = fields[0];
const coderTimeout = fields[1];
const coderSilence = fields[2];
const validatorMax = fields[3];
typeInto(coderMax, '15');
assert.equal(inputs(root)[0], coderMax);
assert.equal(coderMax.className, 'config-dirty');
assert.equal(count(root).textContent, '1 change');
assert.equal(message(root).textContent, 'Unsaved edits in llm.coder.max_tool_turns.');
assert.deepEqual([discard.disabled, review.disabled, save.disabled], [false, false, false]);
typeInto(coderTimeout, '901');
assert.equal(count(root).textContent, '2 changes');
assert.equal(message(root).textContent, 'Unsaved edits in llm.coder.max_tool_turns, llm.coder.timeout_seconds.');
typeInto(coderTimeout, '900');
assert.equal(coderTimeout.className, '');
assert.equal(count(root).textContent, '1 change');
assert.equal(message(root).textContent, 'Unsaved edits in llm.coder.max_tool_turns.');
for (const bad of ['', '1.5', 'abc', '0', '201']) {
  typeInto(coderMax, bad);
  assert.equal(message(root).textContent, 'Enter a whole number in the allowed range.');
  assert.equal(review.disabled, true);
  assert.equal(save.disabled, true);
}
typeInto(coderMax, '15');
assert.equal(review.disabled, false);
assert.equal(save.disabled, false);
await discard.click();
assert.equal(coderMax.value, '12');
assert.equal(coderMax.className, '');
assert.equal(count(root).textContent, '0 changes');
assert.equal(message(root).textContent, 'No unsaved edits.');
assert.deepEqual([discard.disabled, review.disabled, save.disabled], [true, true, true]);

typeInto(coderMax, '15');
typeInto(validatorMax, '4');
assert.equal(message(root).textContent, 'Unsaved edits in llm.coder.max_tool_turns, llm.validator.max_tool_turns.');
const previewBody = {
  diff: '--- config.yml\n+++ config.yml\n@@ -1 +1 @@\n-  max_tool_turns: 12\n+  max_tool_turns: 15\n',
  changes: [{ path: 'llm.coder.max_tool_turns' }, { path: 'llm.validator.max_tool_turns' }],
  valid: true,
  findings: [],
};
queue.push({ ok: true, body: previewBody });
await review.click();
assert.deepEqual(calls[calls.length - 1], {
  url: '/api/config/preview',
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: {
    etag: 'etag-1',
    edits: [
      { path: 'llm.coder.max_tool_turns', value: 15 },
      { path: 'llm.validator.max_tool_turns', value: 4 },
    ],
  },
});
let overlay = find(root, (item) => item.className === 'diff show');
assert.ok(overlay);
const titleRow = find(overlay, (item) => item.children.length >= 2 && item.children[0].textContent === 'Review changes');
assert.equal(titleRow.children[0].textContent, 'Review changes');
assert.equal(titleRow.children[1].textContent, '2 changes');
assert.ok(find(overlay, (item) =>
  item.textContent === 'A diff of config.yml. Saving writes the file; credentials and other settings are never changed.'));
const pre = find(overlay, (item) => item.tagName === 'pre');
assert.deepEqual(
  pre.children.map((item) => item.textContent),
  ['--- config.yml', '+++ config.yml', '@@ -1 +1 @@', '-  max_tool_turns: 12', '+  max_tool_turns: 15'],
);
assert.ok(pre.children[2].className.includes('context'));
assert.ok(pre.children[3].className.includes('removed'));
assert.ok(pre.children[4].className.includes('added'));
assert.equal(button(overlay, 'Write file').disabled, false);
await button(overlay, 'Back').click();
assert.equal(find(root, (item) => item.className === 'diff show'), null);

queue.push({ ok: true, body: { ...previewBody, valid: false, findings: [{ message: 'invalid' }] } });
await review.click();
overlay = find(root, (item) => item.className === 'diff show');
assert.ok(overlay);
assert.equal(button(overlay, 'Write file').disabled, true);
await button(overlay, 'Back').click();

queue.push({ ok: false, body: { error: 'The file changed on disk.' } });
await review.click();
assert.equal(find(root, (item) => item.className === 'diff show'), null);
assert.equal(message(root).textContent, 'The file changed on disk.');
assert.equal(coderMax.value, '15');
assert.equal(validatorMax.value, '4');
assert.equal(coderMax.className, 'config-dirty');

queue.push({ ok: true, body: previewBody });
await save.click();
overlay = find(root, (item) => item.className === 'diff show');
assert.ok(overlay);
const savedPayload = {
  available: true,
  etag: 'etag-2',
  page_token: 'token-2',
  model_selection: payload.model_selection,
  llm: {
    coder: { max_tool_turns: 15, timeout_seconds: 900, silence_timeout_seconds: 120 },
    validator: { max_tool_turns: 4 },
  },
  backup: 'config.yml.bak-20261218T120000Z',
};
queue.push({ ok: true, body: savedPayload });
await button(overlay, 'Write file').click();
assert.deepEqual(calls[calls.length - 1], {
  url: '/api/config/save',
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: {
    etag: 'etag-1',
    edits: [
      { path: 'llm.coder.max_tool_turns', value: 15 },
      { path: 'llm.validator.max_tool_turns', value: 4 },
    ],
    page_token: 'token-1',
  },
});
assert.equal(find(root, (item) => item.className === 'diff show'), null);
assert.equal(coderMax.value, '15');
assert.equal(validatorMax.value, '4');
assert.equal(coderMax.className, '');
assert.equal(validatorMax.className, '');
assert.equal(count(root).textContent, '0 changes');
assert.equal(message(root).textContent, 'Written to config.yml. Backup saved as config.yml.bak-20261218T120000Z.');
assert.deepEqual([discard.disabled, review.disabled, save.disabled], [true, true, true]);

typeInto(coderMax, '16');
assert.equal(message(root).textContent, 'Unsaved edits in llm.coder.max_tool_turns.');
queue.push({ ok: true, body: { diff: '--- config.yml\n+++ config.yml\n-15\n+16\n', changes: [{}], valid: true } });
await save.click();
overlay = find(root, (item) => item.className === 'diff show');
assert.ok(overlay);
assert.deepEqual(calls[calls.length - 1].body, {
  etag: 'etag-2',
  edits: [{ path: 'llm.coder.max_tool_turns', value: 16 }],
});
const savedAgain = {
  available: true,
  etag: 'etag-3',
  page_token: 'token-3',
  model_selection: payload.model_selection,
  llm: {
    coder: { max_tool_turns: 16, timeout_seconds: 900, silence_timeout_seconds: 120 },
    validator: { max_tool_turns: 4 },
  },
};
queue.push({ ok: true, body: savedAgain });
await button(overlay, 'Write file').click();
assert.deepEqual(calls[calls.length - 1].body, {
  etag: 'etag-2',
  edits: [{ path: 'llm.coder.max_tool_turns', value: 16 }],
  page_token: 'token-2',
});
assert.equal(message(root).textContent, 'Written to config.yml.');
assert.equal(coderMax.value, '16');

typeInto(coderTimeout, '950');
queue.push({ ok: true, body: { diff: '-900\n+950\n', changes: [{}], valid: true } });
await review.click();
overlay = find(root, (item) => item.className === 'diff show');
assert.ok(overlay);
queue.push({ ok: false, body: { error: 'Config file changed on disk.' } });
await button(overlay, 'Write file').click();
assert.equal(find(root, (item) => item.className === 'diff show'), null);
assert.equal(coderTimeout.value, '950');
assert.equal(coderTimeout.className, 'config-dirty');
assert.equal(message(root).textContent, 'Config file changed on disk.');
assert.equal(save.disabled, false);
await discard.click();
assert.equal(coderTimeout.value, '900');
assert.equal(coderTimeout.className, '');
assert.equal(message(root).textContent, 'No unsaved edits.');

const unconfigured = await load({
  available: true,
  etag: 'etag-u',
  page_token: 'token-u',
  model_selection: { configured: false },
  llm: { coder: { max_tool_turns: 4 }, validator: { max_tool_turns: 2 } },
});
assert.ok(all(unconfigured, (item) => item.textContent === 'Model selection is not configured.').length);
assert.equal(inputs(unconfigured).length, 2);
const unavailable = await load({ available: false, reason: 'User configuration is unavailable.' });
assert.equal(inputs(unavailable).length, 0);
assert.equal(all(unavailable, (item) => item.tagName === 'button').length, 0);
assert.ok(all(unavailable, (item) => item.textContent === 'User configuration is unavailable.').length);
const failed = await load(null, true);
assert.ok(all(failed, (item) => item.textContent === 'The config dashboard could not be reached.').length);
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [node, "-e", harness, source], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
