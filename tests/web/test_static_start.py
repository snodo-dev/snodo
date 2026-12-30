"""Node and static tests for the getting-started dashboard view."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).parents[2]
STATIC = ROOT / "snodo" / "web" / "static"
SHELL = STATIC / "index.html"
SCRIPT = STATIC / "start.js"
SOURCES = [
    STATIC / "start-parts.js",
    STATIC / "start-models.js",
    STATIC / "start-project.js",
    STATIC / "start-agent.js",
    SCRIPT,
]

STEP_TITLES = (
    ("model_access", "Model access"),
    ("models", "Models"),
    ("project", "Project"),
    ("house_rules", "House rules"),
    ("your_agent", "Your agent"),
    ("watch", "Watch it work"),
)


NODE_PRELUDE = r"""
const assert = require('node:assert/strict');

class E {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.className = '';
    this.textContent = '';
    this.type = '';
    this.value = '';
    this.checked = false;
    this.selected = false;
    this.href = '';
    this.disabled = false;
    this.focused = false;
    this.hidden = false;
    this.style = {};
    this.listeners = {};
    this.attrs = {};
    this.dataset = {};
  }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.children.push(node); return node; }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  addEventListener(name, fn) {
    if (!this.listeners[name]) this.listeners[name] = [];
    this.listeners[name].push(fn);
  }
  dispatch(name, event) {
    const list = this.listeners[name] || [];
    for (const fn of list) fn(event || { type: name, target: this });
  }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return this.attrs[name]; }
  focus() {
    this.focused = true;
    global.document.activeElement = this;
    this.dispatch('focus', { type: 'focus', target: this });
  }
  click() {
    if (this.disabled) return undefined;
    const event = {
      type: 'click',
      target: this,
      defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
    };
    this.dispatch('click', event);
    return event;
  }
}

const textNode = (text) => {
  const node = new E('#text');
  node.textContent = String(text);
  return node;
};

const documentEvents = {};
const windowEvents = {};
const makeEvents = (store) => (name, fn) => {
  if (!store[name]) store[name] = [];
  store[name].push(fn);
};
const fireEvents = (store, name, event) => {
  for (const fn of store[name] || []) fn(event || { type: name });
};

global.document = {
  activeElement: null,
  hidden: false,
  head: new E('head'),
  body: new E('body'),
  documentElement: new E('html'),
  createElement: (tag) => new E(tag),
  createTextNode: (text) => textNode(text),
  createDocumentFragment: () => new E('#fragment'),
  getSelection: () => null,
  addEventListener: makeEvents(documentEvents),
};
global.window = {
  snodoViews: {},
  snodoStart: {},
  location: { hash: '#/start' },
  addEventListener: makeEvents(windowEvents),
};
const setNavigator = (value) => Object.defineProperty(global, 'navigator', {
  value,
  configurable: true,
  writable: true,
});
setNavigator({});

const timers = [];
const clearedTimers = [];
let nextTimerId = 1;
global.setTimeout = (fn, ms) => {
  const id = nextTimerId;
  nextTimerId += 1;
  timers.push({ id, fn, ms, cleared: false });
  return id;
};
global.clearTimeout = (id) => {
  clearedTimers.push(id);
  const found = timers.find((timer) => timer.id === id);
  if (found) found.cleared = true;
};

for (let index = 1; index < process.argv.length; index += 1) {
  eval(process.argv[index]);
}

const start = window.snodoViews.start;
const all = (node) => [node, ...((node.children || []).flatMap(all))];
const text = (node) => String(node.textContent || '') + (node.children || []).map(text).join('');
const find = (node, pred) => all(node).find(pred);
const findAll = (node, pred) => all(node).filter(pred);
const hasClass = (node, className) =>
  String((node && node.className) || '').split(/\s+/).includes(className);
const buttonWithText = (root, label) =>
  find(root, (node) => node.tagName === 'button' && text(node) === label);
const stepButton = (root, title) =>
  find(root, (node) =>
    node.tagName === 'button' &&
    hasClass(node, 'start-step') &&
    text(node).includes(title));
const currentStepTitle = (root) => {
  const button = find(root, (node) =>
    node.tagName === 'button' &&
    hasClass(node, 'start-step') &&
    node.attrs['aria-current'] === 'step');
  return button ? text(find(button, (n) => hasClass(n, 'start-step-label'))) : null;
};
const highlightedStepButtons = (root) =>
  findAll(root, (node) =>
    node.tagName === 'button' &&
    hasClass(node, 'start-step') &&
    (hasClass(node, 'start-step-current') || node.attrs['aria-current'] === 'step'));
const lastPendingTimer = () => {
  for (let index = timers.length - 1; index >= 0; index -= 1) {
    if (!timers[index].cleared) return timers[index];
  }
  return null;
};
const pendingTimers = () => timers.filter((timer) => !timer.cleared);
const fireTimer = (timer) => {
  timer.cleared = true;
  return timer.fn();
};
const flush = async () => {
  for (let round = 0; round < 4; round += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
};

const fetchCalls = [];
let fetchHandler = async () => jsonResponse({});
const jsonResponse = (value, ok = true, status = 200) => ({
  ok,
  status,
  json: async () => value,
});
global.fetch = (url, options = {}) => {
  const call = {
    url: String(url),
    method: (options && options.method) || 'GET',
    rawBody: options && options.body ? String(options.body) : null,
    body: null,
  };
  if (call.rawBody) {
    try { call.body = JSON.parse(call.rawBody); } catch (_) { call.body = null; }
  }
  fetchCalls.push(call);
  try {
    return Promise.resolve(fetchHandler(call.url, options, call));
  } catch (error) {
    return Promise.reject(error);
  }
};

const STEP_DEFS = [
  ['model_access', 'Model access'],
  ['models', 'Models'],
  ['project', 'Project'],
  ['house_rules', 'House rules'],
  ['your_agent', 'Your agent'],
  ['watch', 'Watch it work'],
];
const stepsWith = (doneIds = [], current = undefined) => {
  const done = new Set(doneIds);
  let firstOpen = null;
  const rows = STEP_DEFS.map(([id, title]) => {
    const row = { id, title, done: done.has(id), fact: '', missing: [], commands: [] };
    if (!row.done && firstOpen === null) firstOpen = id;
    return row;
  });
  return { rows, current: current === undefined ? firstOpen : current };
};
const baseData = (overrides = {}) => {
  const made = stepsWith(
    Array.isArray(overrides.done) ? overrides.done : [],
    Object.prototype.hasOwnProperty.call(overrides, 'current') ? overrides.current : undefined,
  );
  const {
    done: _done,
    current: _current,
    steps: _steps,
    ...rest
  } = overrides;
  return {
    steps: made.rows,
    current: made.current,
    access: {
      free: [
        {
          name: 'nvidia',
          label: 'NVIDIA',
          key_url: 'https://build.nvidia.com',
          limits: 'NVIDIA offers these models for testing and evaluation.',
        },
        {
          name: 'openrouter',
          label: 'OpenRouter',
          key_url: 'https://openrouter.ai/keys',
          limits: 'OpenRouter limits its free models.',
        },
      ],
      other: ['anthropic', 'deepseek', 'google', 'openai'],
      stored: [],
    },
    models: {
      roles: [
        { role: 'coder', label: 'Writes the code', model: 'nvidia/a' },
        { role: 'validator', label: 'Checks the work', model: 'nvidia/a' },
        { role: 'classifier', label: 'Sorts the work', model: 'nvidia/a' },
        { role: 'recon', label: 'Looks around the code', model: 'nvidia/a' },
      ],
      answered_before: false,
    },
    starters: [
      { id: 'mdtrail', summary: 'Finds dead links in your docs, without a network.', folder: '/home/person/mdtrail' },
      { id: 'dotgap', summary: 'Finds what is missing in your .env file.', folder: '/home/person/dotgap' },
    ],
    project: { path: '/home/person/mdtrail', starter: 'mdtrail', checks: [{ sentence: 'Git is installed', ok: true, commands: [] }] },
    rules: {
      test_command: 'python3 -m unittest',
      test_command_editable: true,
      trust_warning: 'snodo runs AI agents that execute code in it.',
      set_up: false,
    },
    agents: [{ name: 'Claude Code', state: 'new', start_command: 'claude' }],
    texts: { first: 'Read the snodo guide. Add tests.', second: null },
    cloud: { on: false, declined: true },
    work: null,
    arrived: null,
    home: '/home/person',
    page_token: 'page-token-1',
    ...rest,
  };
};
const newContainer = () => {
  const node = new E('section');
  node.id = 'view-start';
  return node;
};
"""


def _node(body: str) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the getting-started view"
    harness = (
        NODE_PRELUDE
        + "\n(async () => {\n"
        + body
        + "\n})().catch((error) => { console.error(error); process.exitCode = 1; });\n"
    )
    result = subprocess.run(
        [node, "-e", harness, *[path.read_text(encoding="utf-8") for path in SOURCES]],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_start_view_chooses_each_of_the_six_steps_from_data() -> None:
    expectations = [
        ("model_access", [], "Get snodo ready"),
        ("models", ["model_access"], "Checking your models"),
        ("project", ["model_access", "models"], "Pick a project"),
        ("house_rules", ["model_access", "models", "project"], "These are the house rules"),
        ("your_agent", ["model_access", "models", "project", "house_rules"], "Connect the agent you use"),
        ("watch", ["model_access", "models", "project", "house_rules", "your_agent"], "Watch it work"),
    ]
    for step_id, done, sentence in expectations:
        title = dict(STEP_TITLES)[step_id]
        _node(f"""
let currentData = baseData({{ done: {json.dumps(done)}, current: {json.dumps(step_id)} }});
fetchHandler = async (url) => {{
  if (url === '/api/start') return jsonResponse(currentData);
  return jsonResponse({{ ok: true }}, true, 202);
}};
const container = newContainer();
await start(container);
await flush();
assert.equal(currentStepTitle(container), {json.dumps(title)}, {json.dumps(step_id)});
assert.ok(text(container).includes({json.dumps(sentence)}), `{step_id}: ${{text(container)}}`);
assert.equal(
  findAll(container, (node) => node.tagName === 'button' && hasClass(node, 'start-step')).length,
  6,
);
assert.ok(text(container).includes('snodo start'));
assert.ok(text(container).includes('Skip to the dashboard'));
""")
    source = SCRIPT.read_text(encoding="utf-8")
    assert "window.snodoViews.start" in source
    assert "/api/start" in source
    for module_path in (
        "/static/start-parts.js",
        "/static/start-models.js",
        "/static/start-project.js",
        "/static/start-agent.js",
    ):
        assert module_path in source


def test_start_view_moves_on_when_a_step_becomes_done() -> None:
    _node(r"""
let currentData = baseData();
fetchHandler = async (url) => {
  if (url === '/api/start') return jsonResponse(currentData);
  return jsonResponse({ ok: true }, true, 202);
};
const container = newContainer();
await start(container);
assert.equal(currentStepTitle(container), 'Model access');
assert.ok(text(container).includes('Get snodo ready'));

currentData = baseData({ done: ['model_access'], current: 'models' });
await start(container);
await flush();
assert.equal(currentStepTitle(container), 'Models');
assert.ok(text(container).includes('Checking your models'));
""")
    source = SCRIPT.read_text(encoding="utf-8")
    assert "nextStepAfter" in source


def test_models_becomes_done_and_stays_until_choose_a_project() -> None:
    _node(r"""
const checkResult = {
  name: 'check',
  running: false,
  lines: [],
  error: null,
  result: {
    ok: true,
    choices: [],
    roles: [
      { role: 'coder', label: 'Writes the code', model: 'nvidia/a', answered: true },
      { role: 'validator', label: 'Checks the work', model: 'nvidia/a', answered: true },
    ],
  },
};
let currentData = baseData({
  done: ['model_access'],
  current: 'models',
  work: checkResult,
});
fetchHandler = async (url) => {
  if (url === '/api/start') return jsonResponse(currentData);
  return jsonResponse({ ok: true }, true, 202);
};
const container = newContainer();
await start(container);
await flush();
assert.equal(currentStepTitle(container), 'Models');
assert.ok(text(container).includes('Your models are ready'));

currentData = baseData({
  done: ['model_access', 'models'],
  current: 'project',
  work: checkResult,
});
for (let read = 0; read < 3; read += 1) {
  await start(container);
  await flush();
  assert.equal(currentStepTitle(container), 'Models');
  assert.ok(text(container).includes('Your models are ready'));
}

buttonWithText(container, 'Choose a project').click();
assert.equal(currentStepTitle(container), 'Project');
assert.ok(text(container).includes('Pick a project'));
""")
    source = SCRIPT.read_text(encoding="utf-8")
    assert "staysWhenDone" in source


def test_your_agent_becomes_done_and_stays_until_watch_it_work() -> None:
    _node(r"""
let currentData = baseData({
  done: ['model_access', 'models', 'project', 'house_rules'],
  current: 'your_agent',
});
fetchHandler = async (url) => {
  if (url === '/api/start') return jsonResponse(currentData);
  return jsonResponse({ ok: true }, true, 202);
};
const container = newContainer();
await start(container);
await flush();
assert.equal(currentStepTitle(container), 'Your agent');
assert.ok(text(container).includes('Connect the agent you use'));

currentData = baseData({
  done: ['model_access', 'models', 'project', 'house_rules', 'your_agent'],
  current: 'watch',
});
for (let read = 0; read < 3; read += 1) {
  await start(container);
  await flush();
  assert.equal(currentStepTitle(container), 'Your agent');
  assert.ok(text(container).includes('Now ask your agent'));
}

buttonWithText(container, 'Watch it work').click();
assert.equal(currentStepTitle(container), 'Watch it work');
assert.ok(text(container).includes('Watch it work'));
""")
    source = SCRIPT.read_text(encoding="utf-8")
    assert "staysWhenDone" in source


def test_project_and_house_rules_move_on_by_themselves() -> None:
    _node(r"""
let currentData = baseData({
  done: ['model_access', 'models'],
  current: 'project',
});
fetchHandler = async (url) => {
  if (url === '/api/start') return jsonResponse(currentData);
  return jsonResponse({ ok: true }, true, 202);
};
const container = newContainer();
await start(container);
await flush();
assert.equal(currentStepTitle(container), 'Project');
assert.ok(text(container).includes('Pick a project'));

currentData = baseData({
  done: ['model_access', 'models', 'project'],
  current: 'house_rules',
});
await start(container);
await flush();
assert.equal(currentStepTitle(container), 'House rules');
assert.ok(text(container).includes('These are the house rules'));

currentData = baseData({
  done: ['model_access', 'models', 'project', 'house_rules'],
  current: 'your_agent',
});
await start(container);
await flush();
assert.equal(currentStepTitle(container), 'Your agent');
assert.ok(text(container).includes('Connect the agent you use'));
""")


def test_opened_done_step_is_the_only_highlighted_one() -> None:
    _node(r"""
const currentData = baseData({ done: ['model_access'], current: 'models' });
fetchHandler = async (url) => {
  if (url === '/api/start') return jsonResponse(currentData);
  return jsonResponse({ ok: true }, true, 202);
};
const container = newContainer();
await start(container);
await flush();
assert.equal(currentStepTitle(container), 'Models');

stepButton(container, 'Model access').click();
assert.equal(currentStepTitle(container), 'Model access');
assert.equal(highlightedStepButtons(container).length, 1);
assert.ok(hasClass(stepButton(container, 'Model access'), 'start-step-done'));
assert.equal(hasClass(stepButton(container, 'Models'), 'start-step-current'), false);
assert.equal(stepButton(container, 'Models').attrs['aria-current'], 'false');
""")


def test_done_step_can_be_opened_again_and_stays_open() -> None:
    _node(r"""
const currentData = baseData({ done: ['model_access'], current: 'models' });
fetchHandler = async (url) => {
  if (url === '/api/start') return jsonResponse(currentData);
  return jsonResponse({ ok: true }, true, 202);
};
const container = newContainer();
await start(container);
await flush();
assert.equal(currentStepTitle(container), 'Models');

stepButton(container, 'Model access').click();
assert.equal(currentStepTitle(container), 'Model access');
assert.ok(text(container).includes('Get snodo ready'));

await start(container);
await flush();
assert.equal(currentStepTitle(container), 'Model access');
assert.ok(text(container).includes('Get snodo ready'));

stepButton(container, 'Models').click();
assert.equal(currentStepTitle(container), 'Models');
assert.ok(text(container).includes('Checking your models'));
""")
    source = SCRIPT.read_text(encoding="utf-8")
    assert "state.pinned" in source


def test_write_carries_page_token_and_reads_data_again() -> None:
    _node(r"""
let currentData = baseData();
fetchHandler = async (url, options, call) => {
  if (url === '/api/start') return jsonResponse(currentData);
  if (call.method === 'POST' && url === '/api/start/models/use-key') {
    currentData = baseData({
      done: ['model_access'],
      current: 'models',
      access: {
        ...baseData().access,
        stored: ['nvidia'],
      },
    });
    return jsonResponse({ ok: true }, true, 202);
  }
  return jsonResponse({ ok: true }, true, 202);
};
const container = newContainer();
await start(container);
assert.equal(fetchCalls.filter((call) => call.url === '/api/start').length, 1);

buttonWithText(container, 'NVIDIA').click();
buttonWithText(container, 'Check now').click();
await flush();

const writes = fetchCalls.filter((call) => call.method === 'POST' && call.url === '/api/start/models/use-key');
assert.equal(writes.length, 1);
assert.equal(writes[0].body.provider, 'nvidia');
assert.equal(writes[0].body.page_token, 'page-token-1');
const reads = fetchCalls.filter((call) => call.method === 'GET' && call.url === '/api/start');
assert.ok(reads.length >= 2, `expected a fresh read after the write, got ${reads.length}`);
assert.equal(currentStepTitle(container), 'Models');
""")
    source = SCRIPT.read_text(encoding="utf-8")
    assert "page_token" in source
    assert "performAct" in source


def test_faster_polling_and_its_end_and_stopping_when_hidden_or_left() -> None:
    _node(r"""
let currentData = baseData({
  done: ['model_access', 'models', 'project', 'house_rules', 'your_agent', 'watch'],
  current: null,
  work: { name: 'check', running: true, lines: ['Checking the models.'], result: null, error: null },
});
fetchHandler = async (url) => {
  if (url === '/api/start') return jsonResponse(currentData);
  return jsonResponse({ ok: true }, true, 202);
};
const container = newContainer();
await start(container);
await flush();
let timer = lastPendingTimer();
assert.ok(timer, 'a poll timer was scheduled');
assert.equal(timer.ms, 2000);

currentData = baseData({
  done: ['model_access', 'models', 'project', 'house_rules', 'your_agent', 'watch'],
  current: null,
  work: { name: 'check', running: false, lines: [], result: { ok: true }, error: null },
});
fireTimer(timer);
await flush();
timer = lastPendingTimer();
assert.ok(timer, 'the usual timer was scheduled');
assert.equal(timer.ms, 10000);

global.document.hidden = true;
fireEvents(documentEvents, 'visibilitychange');
assert.equal(lastPendingTimer(), null);
assert.ok(clearedTimers.includes(timer.id));

global.document.hidden = false;
await start(container);
await flush();
timer = lastPendingTimer();
assert.ok(timer);
assert.equal(timer.ms, 10000);
window.location.hash = '#/now';
fireEvents(windowEvents, 'hashchange');
assert.equal(lastPendingTimer(), null);
assert.ok(clearedTimers.includes(timer.id));
""")
    source = SCRIPT.read_text(encoding="utf-8")
    assert "2000" in source and "10000" in source
    assert "document.hidden" in source or "documentIsHidden" in source


def test_server_error_shows_a_sentence_and_tries_again() -> None:
    _node(r"""
let fail = true;
const currentData = baseData();
fetchHandler = async (url) => {
  if (url === '/api/start') {
    if (fail) throw new Error('down');
    return jsonResponse(currentData);
  }
  return jsonResponse({ ok: true }, true, 202);
};
const container = newContainer();
await start(container);
assert.ok(text(container).includes('The server could not be reached.'));
const errorNode = find(container, (node) => node.attrs.role === 'alert');
assert.ok(errorNode);
const timer = lastPendingTimer();
assert.ok(timer);

fail = false;
fireTimer(timer);
await flush();
assert.ok(text(container).includes('Get snodo ready'));
assert.ok(fetchCalls.filter((call) => call.url === '/api/start').length >= 2);
""")
    source = SCRIPT.read_text(encoding="utf-8")
    assert "The server could not be reached." in source
    assert "catch (_)" in source


def test_typed_folder_and_focus_survive_refresh_and_text_stays_text() -> None:
    _node(r"""
const currentData = baseData({
  done: ['model_access', 'models'],
  current: 'project',
  project: null,
});
fetchHandler = async (url) => {
  if (url === '/api/start') return jsonResponse(currentData);
  return jsonResponse({ ok: true }, true, 202);
};
const container = newContainer();
await start(container);
find(container, (node) => node.tagName === 'button' && text(node).includes('A project of mine')).click();
const input = find(container, (node) => node.tagName === 'input' && node.type === 'text');
assert.ok(input);
input.focus();
input.value = '~/code/my-app';
input.dispatch('input', { type: 'input', target: input });
input.dispatch('change', { type: 'change', target: input });

await start(container);
const redrawn = find(container, (node) => node.tagName === 'input' && node.type === 'text');
assert.equal(redrawn.value, '~/code/my-app');
assert.equal(redrawn.focused, true);

const planted = '<script>alert(1)</script>';
const poisoned = baseData({
  done: ['model_access', 'models'],
  current: 'project',
  project: null,
  starters: [{ id: 'mdtrail', summary: planted, folder: '/home/person/mdtrail' }],
});
fetchHandler = async (url) => {
  if (url === '/api/start') return jsonResponse(poisoned);
  return jsonResponse({ ok: true }, true, 202);
};
await start(container);
await flush();
assert.ok(text(container).includes(planted));
assert.equal(findAll(container, (node) => node.tagName === 'script').length, 0);
assert.equal(find(container, (node) => node.attrs.role === 'alert' && text(node).includes(planted)), undefined);
""")
    source = SCRIPT.read_text(encoding="utf-8")
    for forbidden in (
        "innerHTML",
        "insertAdjacentHTML",
        "outerHTML",
        "XMLHttpRequest",
        "document.write",
    ):
        assert forbidden not in source
    assert not re.search(r"https?://", source, re.IGNORECASE)
    assert "textContent" in source and "createElement" in source
    assert "localStorage" not in source and "sessionStorage" not in source


def _index_script() -> str:
    html = SHELL.read_text(encoding="utf-8")
    return html.split("<script>", 1)[1].split("</script>", 1)[0]


def _node_index(projects: list[dict]) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the dashboard shell"
    harness = r"""
const assert = require('node:assert/strict');
class E {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.textContent = '';
    this.dataset = {};
    this.listeners = {};
    this.className = '';
  }
  append(...nodes) { this.children.push(...nodes); }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  setAttribute() {}
  removeAttribute() {}
}
const byId = {};
for (const id of ['host', 'project-identity', 'updated', 'theme-toggle', 'view-now']) {
  byId[id] = new E('div');
}
const documentEvents = {};
const windowEvents = {};
global.document = {
  hidden: false,
  documentElement: new E('html'),
  head: new E('head'),
  getElementById: (id) => byId[id] || new E('div'),
  querySelectorAll: () => [],
  createElement: (tag) => new E(tag),
  addEventListener: (name, fn) => { documentEvents[name] = fn; },
};
global.window = {
  addEventListener: (name, fn) => { windowEvents[name] = fn; },
};
global.location = { hash: '' };
global.history = { replaceState() {} };
global.matchMedia = () => ({ matches: false });
global.setInterval = () => 1;
global.clearInterval = () => {};
const projects = JSON.parse(process.argv[2]);
global.fetch = async (url) => {
  if (url === '/api/projects') return { ok: true, json: async () => projects };
  if (url === '/api/identity') return { ok: true, json: async () => ({ name: 'x', remote: 'local' }) };
  return { ok: true, json: async () => ({}) };
};
eval(process.argv[1]);
(async () => {
  for (let round = 0; round < 4; round += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  assert.equal(location.hash, process.argv[3]);
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [node, "-e", harness, _index_script(), __import__("json").dumps(projects), '/start' if not projects else '/now'],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_start_page_opens_without_projects_and_now_opens_with_one() -> None:
    html = SHELL.read_text(encoding="utf-8")
    assert '<button type="button" data-view="start" data-hash="#/start">Getting started</button>' in html
    assert '<section class="view" id="view-start" aria-label="Getting started" hidden></section>' in html
    assert 'names.push("start")' in html
    assert 'fetch("/api/projects")' in html
    assert html.index('data-view="chat"') < html.index('data-view="start"')
    _node_index([])
    _node_index([{"name": "demo", "path": "/tmp/demo"}])
