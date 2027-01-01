"""Node tests for the dashboard header project choice and page loading."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).parents[2]
SHELL = ROOT / "snodo" / "web" / "static" / "index.html"
CHOICE = ROOT / "snodo" / "web" / "static" / "project-choice.js"


def _index_script() -> str:
    html = SHELL.read_text(encoding="utf-8")
    return html.split("<script>", 1)[1].split("</script>", 1)[0]


PRELUDE = r"""
const assert = require('node:assert/strict');
const CHOICE_SOURCE = %s;
const INDEX_SOURCE = %s;

const jsonResponse = (value, ok = true, status = 200) => ({
  ok,
  status,
  json: async () => value,
});

const makeDeferred = () => {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
};

const makeStorage = (initial = {}) => {
  const map = new Map(Object.entries(initial));
  return {
    getItem(key) { return map.has(key) ? map.get(key) : null; },
    setItem(key, value) { map.set(key, String(value)); },
    removeItem(key) { map.delete(key); },
  };
};

const matches = (node, selector) => {
  if (!node || node.nodeType !== 1) return false;
  if (selector.startsWith('.')) return String(node.className || '').split(/\s+/).includes(selector.slice(1));
  if (selector.startsWith('#')) return node.id === selector.slice(1);
  const attr = selector.match(/^\[([\w-]+)(?:="([^"]*)")?\]$/);
  if (attr) {
    return attr[2] === undefined
      ? Object.prototype.hasOwnProperty.call(node.attrs, attr[1])
      : node.attrs[attr[1]] === attr[2];
  }
  return String(node.tagName).toLowerCase() === selector.toLowerCase();
};

const walk = (start, visit) => {
  for (const child of start.childNodes || []) {
    visit(child);
    walk(child, visit);
  }
};

class Node {
  constructor(tag, text) {
    this.tagName = String(tag).toUpperCase();
    this.nodeType = this.tagName === '#TEXT' ? 3 : 1;
    this.childNodes = [];
    this.parentNode = null;
    this.attrs = {};
    this.listeners = {};
    this.dataset = {};
    this.className = '';
    this.id = '';
    this.hidden = false;
    this._text = text === undefined ? '' : String(text);
    this.value = '';
    this.selected = false;
  }
  get children() { return this.childNodes.filter((node) => node.nodeType === 1); }
  get firstChild() { return this.childNodes[0] || null; }
  get textContent() {
    if (this.nodeType === 3) return this._text;
    if (this.childNodes.length) return this.childNodes.map((node) => node.textContent).join('');
    return this._text;
  }
  set textContent(value) {
    this._text = value === undefined || value === null ? '' : String(value);
    if (this.nodeType !== 3) {
      for (const child of this.childNodes) child.parentNode = null;
      this.childNodes = [];
    }
  }
  append(...nodes) {
    for (const value of nodes) {
      if (value === undefined || value === null) continue;
      const node = typeof value === 'string' ? new Node('#text', value) : value;
      if (node.parentNode) node.parentNode.removeChild(node);
      node.parentNode = this;
      this.childNodes.push(node);
    }
  }
  appendChild(node) { this.append(node); return node; }
  removeChild(node) {
    const index = this.childNodes.indexOf(node);
    if (index !== -1) this.childNodes.splice(index, 1);
    node.parentNode = null;
    return node;
  }
  replaceChildren(...nodes) {
    for (const child of this.childNodes) child.parentNode = null;
    this.childNodes = [];
    this._text = '';
    this.append(...nodes);
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  setAttribute(name, value) {
    this.attrs[name] = String(value);
    if (name === 'id') this.id = String(value);
    if (name === 'class') this.className = String(value);
  }
  getAttribute(name) {
    if (name === 'id') return this.id || null;
    if (name === 'class') return this.className || null;
    return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null;
  }
  removeAttribute(name) {
    delete this.attrs[name];
    if (name === 'id') this.id = '';
    if (name === 'class') this.className = '';
  }
  addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); }
  dispatch(name) {
    for (const fn of (this.listeners[name] || []).slice()) fn({ type: name, target: this });
  }
  querySelectorAll(selector) {
    const parts = String(selector).trim().split(/\s+/);
    const last = parts[parts.length - 1];
    const found = [];
    walk(this, (node) => { if (matches(node, last)) found.push(node); });
    return found;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

const createDocument = () => {
  const root = new Node('html');
  const head = new Node('head');
  const body = new Node('body');
  root.append(head, body);
  const doc = {
    hidden: false,
    documentElement: root,
    head,
    body,
    listeners: {},
    createElement: (tag) => new Node(tag),
    createTextNode: (text) => new Node('#text', text),
    getElementById(id) {
      let found = null;
      walk(root, (node) => { if (!found && node.id === id) found = node; });
      return found;
    },
    querySelectorAll: (selector) => root.querySelectorAll(selector),
    querySelector: (selector) => root.querySelector(selector),
    addEventListener(name, fn) { (this.listeners[name] ||= []).push(fn); },
  };
  return { doc, root, head, body };
};

const base = () => {
  global.setImmediate = setImmediate;
};

let fetchCalls = [];
let fetchHandler = async () => jsonResponse({});
let currentIntervals = new Map();
let nextIntervalId = 1;

const latestInterval = () => {
  let latest = null;
  for (const entry of currentIntervals.values()) {
    if (!entry.cleared && entry.ms === 10000) latest = entry;
  }
  return latest;
};

const flush = async (rounds = 25) => {
  for (let index = 0; index < rounds; index += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
};

const openPage = async (options = {}) => {
  const projects = options.projects || [];
  const identities = options.identities || {};
  const { doc, root, head, body } = createDocument();
  const windowListeners = {};
  const intervals = new Map();
  currentIntervals = intervals;
  nextIntervalId = 1;

  const header = doc.createElement('header');
  const nav = doc.createElement('nav');
  for (const name of ['now', 'delivery', 'stats', 'gates', 'plans', 'mail', 'protocol', 'config', 'chat', 'start']) {
    const button = doc.createElement('button');
    button.dataset.view = name;
    button.dataset.hash = '#/' + name;
    button.setAttribute('data-view', name);
    button.setAttribute('data-hash', '#/' + name);
    button.textContent = name;
    nav.append(button);
  }
  const topbarRight = doc.createElement('div');
  const identity = doc.createElement('span');
  identity.id = 'project-identity';
  identity.className = 'project-identity';
  const host = doc.createElement('span');
  host.id = 'host';
  const updated = doc.createElement('time');
  updated.id = 'updated';
  const theme = doc.createElement('button');
  theme.id = 'theme-toggle';
  topbarRight.append(identity, host, updated, theme);
  header.append(nav, topbarRight);
  const notice = doc.createElement('p');
  notice.id = 'update-notice';
  notice.className = 'update-notice';
  notice.setAttribute('role', 'status');
  notice.setAttribute('aria-live', 'polite');
  notice.hidden = true;
  const main = doc.createElement('main');
  const sections = {};
  for (const name of ['now', 'delivery', 'stats', 'gates', 'plans', 'plan', 'mail', 'protocol', 'config', 'chat', 'start']) {
    const section = doc.createElement('section');
    section.className = 'view';
    section.id = name === 'protocol' ? 'protocol-view' : 'view-' + name;
    section.hidden = name !== 'now';
    sections[name] = section;
    main.append(section);
  }
  body.append(header, notice, main);
  doc.documentElement = root;

  const originalAppend = head.append.bind(head);
  head.append = (...nodes) => {
    originalAppend(...nodes);
    for (const node of nodes) {
      if (node && node.tagName === 'SCRIPT') {
        setImmediate(() => { if (typeof node.onload === 'function') node.onload(); });
      }
    }
  };

  let currentHash = options.hash === undefined ? '#/now' : options.hash;
  const location = {
    get hash() { return currentHash; },
    set hash(value) {
      const next = String(value);
      const normalized = next.startsWith('#') ? next : '#' + next;
      if (normalized === currentHash) return;
      currentHash = normalized;
      setImmediate(() => {
        for (const fn of (windowListeners.hashchange || []).slice()) fn();
      });
    },
    host: 'localhost:7873',
  };
  const history = {
    replaceState(_state, _title, url) {
      if (typeof url === 'string') currentHash = url;
    },
  };

  fetchCalls = [];
  fetchHandler = async (url) => {
    if (url === '/api/projects') return jsonResponse(projects);
    if (url.startsWith('/api/identity')) {
      if (typeof options.identityHandler === 'function') return options.identityHandler(url);
      const query = new URLSearchParams(url.includes('?') ? url.split('?')[1] : '');
      const project = query.get('project');
      if (project && identities[project]) return jsonResponse(identities[project]);
      if (identities.default) return jsonResponse(identities.default);
      return jsonResponse({ name: projects[0] ? projects[0].name : 'No project', remote: 'local' });
    }
    if (typeof options.fetchHandler === 'function') return options.fetchHandler(url);
    return jsonResponse({});
  };

  global.document = doc;
  global.location = location;
  global.history = history;
  global.matchMedia = () => ({ matches: false });
  global.setInterval = (fn, ms) => {
    const id = nextIntervalId++;
    intervals.set(id, { id, fn, ms, cleared: false });
    return id;
  };
  global.clearInterval = (id) => {
    const entry = intervals.get(id);
    if (entry) entry.cleared = true;
  };
  global.fetch = (url) => {
    fetchCalls.push(String(url));
    return Promise.resolve().then(() => fetchHandler(String(url)));
  };

  const win = {
    location,
    sessionStorage: makeStorage(options.session),
    localStorage: makeStorage(options.local),
    fetch: global.fetch,
    addEventListener(name, fn) { (windowListeners[name] ||= []).push(fn); },
    snodoViews: {},
  };
  const defaultView = async (container) => { container.textContent = 'view'; };
  for (const name of ['now', 'delivery', 'stats', 'gates', 'plans', 'plan', 'mail', 'protocol', 'config', 'chat', 'start']) {
    win.snodoViews[name] = (options.views && options.views[name]) || defaultView;
  }
  global.window = win;

  eval(CHOICE_SOURCE);
  eval(INDEX_SOURCE);
  await flush(options.rounds || 25);

  return { doc, window: win, location, history, sections, intervals, fetchCalls };
};
"""


def _node(body: str) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the dashboard shell"
    choice = json.dumps(CHOICE.read_text(encoding="utf-8"))
    index = json.dumps(_index_script())
    harness = (
        (PRELUDE % (choice, index))
        + "\n(async () => {\n"
        + body
        + "\n})().catch((error) => { console.error(error); process.exitCode = 1; });\n"
    )
    result = subprocess.run(
        [node, "-e", harness],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_two_projects_show_a_labelled_selection_and_remote() -> None:
    _node("""
const rendered = [];
const { doc, fetchCalls } = await openPage({
  hash: '#/now',
  projects: [
    { name: 'alpha', path: '/work/alpha', current: true },
    { name: 'beta', path: '/work/beta', current: false },
  ],
  identities: {
    alpha: { name: 'alpha', remote: 'github.com/org/alpha' },
    beta: { name: 'beta', remote: 'github.com/org/beta' },
  },
  views: {
    now: async (container) => {
      rendered.push(window.snodoProject.chosen());
      container.textContent = 'Now ' + window.snodoProject.chosen();
    },
  },
});
const header = doc.getElementById('project-identity');
const label = header.querySelector('label');
const select = header.querySelector('select');
const options = select.querySelectorAll('option');
assert.equal(label.textContent, 'Project');
assert.equal(label.getAttribute('for'), select.id);
assert.deepEqual(options.map((option) => option.value), ['', 'alpha', 'beta']);
assert.deepEqual(options.map((option) => option.textContent), ['All projects', 'alpha', 'beta']);
assert.equal(select.value, 'alpha');
assert.equal(options[1].selected, true);
assert.equal(doc.getElementById('project-remote').textContent, 'github.com/org/alpha');
assert.deepEqual(rendered, ['alpha']);
assert.ok(fetchCalls.some((url) => url.startsWith('/api/identity?project=alpha')));

select.value = 'beta';
select.dispatch('change');
await flush();
assert.equal(window.snodoProject.chosen(), 'beta');
assert.equal(select.value, 'beta');
assert.equal(doc.getElementById('project-remote').textContent, 'github.com/org/beta');
assert.equal(rendered[rendered.length - 1], 'beta');
assert.ok(fetchCalls.some((url) => url.startsWith('/api/identity?project=beta')));
""")
    _node("""
const { doc, fetchCalls } = await openPage({
  hash: '#/now',
  projects: [
    { name: 'alpha', path: '/work/alpha', current: true },
    { name: 'beta', path: '/work/beta', current: false },
  ],
  identities: {
    alpha: { name: 'alpha', remote: 'github.com/org/alpha' },
    beta: { name: 'beta', remote: 'github.com/org/beta' },
  },
});
const header = doc.getElementById('project-identity');
assert.ok(header.querySelector('select'));
assert.equal(window.snodoProject.chosen(), 'alpha');
assert.ok(fetchCalls.some((url) => url.startsWith('/api/identity?project=')));
""")


def test_one_project_shows_the_name_as_text() -> None:
    _node("""
const { doc, fetchCalls } = await openPage({
  hash: '#/now',
  projects: [{ name: 'demo', path: '/tmp/demo', current: true }],
  identities: { default: { name: 'demo', remote: 'github.com/org/demo' } },
});
const header = doc.getElementById('project-identity');
assert.equal(header.querySelector('select'), null);
assert.equal(header.querySelector('label'), null);
assert.ok(!header.textContent.includes('All projects'));
assert.equal(header.textContent, 'demo: github.com/org/demo');
assert.equal(header.title, 'demo: github.com/org/demo');
assert.ok(fetchCalls.includes('/api/identity'));
assert.ok(!fetchCalls.some((url) => url.startsWith('/api/identity?')));
""")


def test_no_projects_opens_getting_started_without_a_selection() -> None:
    _node("""
const { doc, location } = await openPage({
  hash: '',
  projects: [],
  identities: { default: { name: 'No project', remote: 'local' } },
});
const header = doc.getElementById('project-identity');
assert.equal(header.querySelector('select'), null);
assert.equal(header.textContent, 'No project: local');
assert.equal(String(location.hash).replace(/^#/, ''), '/start');
assert.equal(doc.getElementById('view-start').hidden, false);
assert.equal(doc.getElementById('view-now').hidden, true);
""")


def test_two_projects_with_the_same_folder_name_use_the_folder_above() -> None:
    _node("""
const { doc, fetchCalls } = await openPage({
  hash: '#/now',
  projects: [
    { name: 'shop', path: '/one/shop', current: false },
    { name: 'shop', path: '/two/shop', current: true },
    { name: 'other', path: '/work/other', current: false },
  ],
  identities: {
    '/one/shop': { name: 'shop', remote: 'github.com/one/shop' },
    '/two/shop': { name: 'shop', remote: 'github.com/two/shop' },
    other: { name: 'other', remote: 'github.com/work/other' },
  },
});
const header = doc.getElementById('project-identity');
const select = header.querySelector('select');
const options = select.querySelectorAll('option');
assert.deepEqual(options.map((option) => option.value), ['', '/one/shop', '/two/shop', 'other']);
assert.deepEqual(options.map((option) => option.textContent), ['All projects', 'one/shop', 'two/shop', 'other']);
assert.equal(select.value, '/two/shop');
assert.equal(options[2].selected, true);
assert.equal(doc.getElementById('project-remote').textContent, 'github.com/two/shop');

select.value = '/one/shop';
select.dispatch('change');
await flush();
assert.equal(window.snodoProject.chosen(), '/one/shop');
assert.equal(doc.getElementById('project-remote').textContent, 'github.com/one/shop');
const lastIdentity = fetchCalls.filter((url) => url.startsWith('/api/identity?')).pop();
assert.equal(new URLSearchParams(lastIdentity.split('?')[1]).get('project'), '/one/shop');
""")


def test_a_change_while_an_answer_is_on_its_way_hides_the_old_answer() -> None:
    _node("""
const first = makeDeferred();
const second = makeDeferred();
const calls = [];
const { doc } = await openPage({
  hash: '#/now',
  projects: [
    { name: 'alpha', path: '/work/alpha', current: true },
    { name: 'beta', path: '/work/beta', current: false },
  ],
  identities: {
    alpha: { name: 'alpha', remote: 'github.com/org/alpha' },
    beta: { name: 'beta', remote: 'github.com/org/beta' },
  },
  views: {
    now: (container) => {
      const project = window.snodoProject.chosen();
      calls.push(project);
      const gate = project === 'alpha' ? first : second;
      return gate.promise.then(() => {
        container.textContent = 'answer-' + project;
      });
    },
  },
});
const container = doc.getElementById('view-now');
assert.deepEqual(calls, ['alpha']);
assert.equal(container.getAttribute('aria-busy'), 'true');
assert.ok(container.querySelector('.view-skeleton'));

const select = doc.getElementById('project-identity').querySelector('select');
select.value = 'beta';
select.dispatch('change');
await flush();
assert.deepEqual(calls, ['alpha', 'beta']);
assert.equal(container.getAttribute('aria-busy'), 'true');
assert.ok(container.querySelector('.view-skeleton'));
assert.ok(!container.textContent.includes('answer-alpha'));

first.resolve();
await flush();
assert.ok(!container.textContent.includes('answer-alpha'));
assert.equal(container.getAttribute('aria-busy'), 'true');
assert.ok(container.querySelector('.view-skeleton'));

second.resolve();
await flush();
assert.ok(container.textContent.includes('answer-beta'));
assert.ok(!container.textContent.includes('answer-alpha'));
assert.equal(container.getAttribute('aria-busy'), null);
""")


def test_no_second_request_starts_while_the_first_one_waits() -> None:
    _node("""
const first = makeDeferred();
const endpointCalls = [];
const { doc, intervals } = await openPage({
  hash: '#/now',
  projects: [
    { name: 'alpha', path: '/work/alpha', current: true },
    { name: 'beta', path: '/work/beta', current: false },
  ],
  identities: {
    alpha: { name: 'alpha', remote: 'github.com/org/alpha' },
    beta: { name: 'beta', remote: 'github.com/org/beta' },
  },
  fetchHandler: (url) => {
    if (url.startsWith('/api/now')) {
      endpointCalls.push(url);
      return first.promise.then(() => jsonResponse({ ok: true }));
    }
    return jsonResponse({});
  },
  views: {
    now: async (container) => {
      const response = await fetch('/api/now?' + window.snodoProject.query());
      await response.json();
      container.textContent = 'loaded-' + window.snodoProject.chosen();
    },
  },
});
const container = doc.getElementById('view-now');
assert.equal(endpointCalls.length, 1);
assert.equal(new URLSearchParams(endpointCalls[0].split('?')[1]).get('project'), 'alpha');
const timer = latestInterval();
assert.ok(timer);
assert.equal(timer.ms, 10000);

for (let index = 0; index < 3; index += 1) timer.fn();
for (const fn of (doc.listeners.visibilitychange || []).slice()) fn();
await flush();
assert.equal(endpointCalls.length, 1);
assert.equal(container.getAttribute('aria-busy'), 'true');
assert.ok(container.querySelector('.view-skeleton'));

first.resolve();
await flush();
assert.equal(endpointCalls.length, 1);
assert.ok(container.textContent.includes('loaded-alpha'));
assert.equal(container.getAttribute('aria-busy'), null);

timer.fn();
await flush();
assert.equal(endpointCalls.length, 2);
""")


def test_project_change_does_not_reload_config_dispatch_or_getting_started() -> None:
    _node("""
for (const name of ['config', 'chat', 'start']) {
  const calls = [];
  const { doc } = await openPage({
    hash: '#/' + name,
    projects: [
      { name: 'alpha', path: '/work/alpha', current: true },
      { name: 'beta', path: '/work/beta', current: false },
    ],
    identities: {
      alpha: { name: 'alpha', remote: 'github.com/org/alpha' },
      beta: { name: 'beta', remote: 'github.com/org/beta' },
    },
    views: {
      [name]: async (container) => { calls.push(name); container.textContent = name; },
    },
  });
  const header = doc.getElementById('project-identity');
  const select = header.querySelector('select');
  assert.ok(select);
  select.value = 'beta';
  select.dispatch('change');
  await flush();
  assert.equal(calls.length, 1);
  assert.equal(header.querySelector('select'), select);
}
""")

def test_choosing_all_projects_hides_the_remote_and_going_back_shows_it() -> None:
    _node("""
const rendered = [];
const { doc, fetchCalls } = await openPage({
  hash: '#/now',
  projects: [
    { name: 'alpha', path: '/work/alpha', current: true },
    { name: 'beta', path: '/work/beta', current: false },
  ],
  identities: {
    alpha: { name: 'alpha', remote: 'github.com/org/alpha', restart_needed: false },
    beta: { name: 'beta', remote: 'github.com/org/beta', restart_needed: false },
    default: { name: 'alpha', remote: 'github.com/org/alpha', restart_needed: false },
  },
  views: {
    now: async (container) => {
      rendered.push(window.snodoProject.chosen());
      container.textContent = 'Now ' + window.snodoProject.chosen();
    },
  },
});
const header = doc.getElementById('project-identity');
const select = header.querySelector('select');
const remote = doc.getElementById('project-remote');
assert.equal(select.querySelectorAll('option')[0].textContent, 'All projects');
assert.equal(select.value, 'alpha');
assert.equal(remote.hidden, false);
assert.equal(remote.textContent, 'github.com/org/alpha');

select.value = '';
select.dispatch('change');
await flush();
assert.equal(window.snodoProject.isAll(), true);
assert.equal(window.snodoProject.chosen(), '');
assert.equal(select.value, '');
assert.equal(select.title, 'All projects');
assert.equal(remote.hidden, true);
assert.equal(remote.textContent, '');
assert.equal(remote.title, '');
assert.equal(header.title, 'All projects');
assert.equal(rendered[rendered.length - 1], '');

select.value = 'beta';
select.dispatch('change');
await flush();
assert.equal(window.snodoProject.isAll(), false);
assert.equal(window.snodoProject.chosen(), 'beta');
assert.equal(remote.hidden, false);
assert.equal(remote.textContent, 'github.com/org/beta');
assert.equal(header.title, 'beta: github.com/org/beta');
assert.equal(rendered[rendered.length - 1], 'beta');
const identityCalls = fetchCalls.filter((url) => url.startsWith('/api/identity'));
assert.ok(identityCalls.some((url) => url === '/api/identity'));
assert.ok(identityCalls.some((url) => url.startsWith('/api/identity?project=beta')));
""")
    _node("""
const { doc } = await openPage({
  hash: '#/now',
  projects: [
    { name: 'alpha', path: '/work/alpha', current: false },
    { name: 'beta', path: '/work/beta', current: false },
  ],
  identities: {
    default: { name: 'alpha', remote: 'github.com/org/alpha', restart_needed: false },
  },
  session: { 'snodo-project': '*' },
});
const header = doc.getElementById('project-identity');
const select = header.querySelector('select');
assert.equal(window.snodoProject.isAll(), true);
assert.equal(select.value, '');
assert.equal(select.title, 'All projects');
assert.equal(select.querySelectorAll('option')[0].selected, true);
const remote = doc.getElementById('project-remote');
assert.equal(remote.hidden, true);
assert.equal(remote.textContent, '');
""")
    _node("""
const { doc } = await openPage({
  hash: '#/now',
  projects: [{ name: 'demo', path: '/tmp/demo', current: true }],
  identities: { default: { name: 'demo', remote: 'github.com/org/demo', restart_needed: false } },
  session: { 'snodo-project': '*' },
});
const header = doc.getElementById('project-identity');
assert.equal(header.querySelector('select'), null);
assert.equal(header.textContent, 'demo: github.com/org/demo');
""")


def test_restart_line_shows_for_true_or_missing_and_hides_for_false() -> None:
    _node("""
const { doc, intervals } = await openPage({
  hash: '#/now',
  projects: [{ name: 'demo', path: '/tmp/demo', current: true }],
  identities: { default: { name: 'demo', remote: 'github.com/org/demo', restart_needed: true } },
});
const notice = doc.getElementById('update-notice');
assert.equal(notice.hidden, false);
assert.equal(notice.textContent, 'snodo was updated. Restart the dashboard to use the new version.');
assert.equal(notice.getAttribute('role'), 'status');
assert.equal(notice.getAttribute('aria-live'), 'polite');
const restartTimer = [...intervals.values()].find((entry) => entry.ms === 60000);
assert.ok(restartTimer);
""")
    _node("""
const { doc, intervals } = await openPage({
  hash: '#/now',
  projects: [{ name: 'demo', path: '/tmp/demo', current: true }],
  identities: { default: { name: 'demo', remote: 'github.com/org/demo' } },
});
const notice = doc.getElementById('update-notice');
assert.equal(notice.hidden, false);
assert.equal(notice.textContent, 'snodo was updated. Restart the dashboard to use the new version.');
const restartTimer = [...intervals.values()].find((entry) => entry.ms === 60000);
assert.ok(restartTimer);
""")
    _node("""
const identity = { name: 'demo', remote: 'github.com/org/demo', restart_needed: true };
const { doc, intervals, fetchCalls } = await openPage({
  hash: '#/now',
  projects: [{ name: 'demo', path: '/tmp/demo', current: true }],
  identities: { default: identity },
});
const notice = doc.getElementById('update-notice');
assert.equal(notice.hidden, false);
assert.equal(notice.textContent, 'snodo was updated. Restart the dashboard to use the new version.');
const restartTimer = [...intervals.values()].find((entry) => entry.ms === 60000);
assert.ok(restartTimer);
const before = fetchCalls.filter((url) => url === '/api/identity').length;
identity.restart_needed = false;
restartTimer.fn();
await flush();
assert.ok(fetchCalls.filter((url) => url === '/api/identity').length > before);
assert.equal(notice.hidden, true);
assert.equal(notice.textContent, '');
""")
    _node("""
const { doc } = await openPage({
  hash: '#/now',
  projects: [{ name: 'demo', path: '/tmp/demo', current: true }],
  identities: { default: { name: 'demo', remote: 'github.com/org/demo', restart_needed: false } },
});
const notice = doc.getElementById('update-notice');
assert.equal(notice.hidden, true);
assert.equal(notice.textContent, '');
""")


def test_stopped_line_requires_two_unreachable_checks() -> None:
    _node("""
const identity = { name: 'demo', remote: 'github.com/org/demo', restart_needed: false };
let offline = false;
const { doc, intervals } = await openPage({
  hash: '#/now',
  projects: [{ name: 'demo', path: '/tmp/demo', current: true }],
  identityHandler: () => offline ? Promise.reject(new Error('offline')) : jsonResponse(identity),
});
const notice = doc.getElementById('update-notice');
const dashboardTimer = [...intervals.values()].find((entry) => entry.fn.name === 'checkDashboard');
assert.ok(dashboardTimer);
assert.equal(dashboardTimer.ms, 10000);
assert.equal(notice.hidden, true);

offline = true;
dashboardTimer.fn();
await flush();
assert.equal(notice.hidden, true);
assert.equal(notice.textContent, '');

dashboardTimer.fn();
await flush();
assert.equal(notice.hidden, false);
assert.equal(notice.textContent, 'This dashboard has stopped. Start it again with snodo dashboard --web.');
""")


def test_error_status_is_an_answer_not_a_stopped_dashboard() -> None:
    _node("""
const identity = { name: 'demo', remote: 'github.com/org/demo', restart_needed: false };
let errorStatus = false;
const { doc, intervals } = await openPage({
  hash: '#/now',
  projects: [{ name: 'demo', path: '/tmp/demo', current: true }],
  identityHandler: () => errorStatus
    ? jsonResponse({ error: 'unavailable' }, false, 500)
    : jsonResponse(identity),
});
const notice = doc.getElementById('update-notice');
const dashboardTimer = [...intervals.values()].find((entry) => entry.fn.name === 'checkDashboard');
errorStatus = true;
dashboardTimer.fn();
await flush();
dashboardTimer.fn();
await flush();
assert.equal(notice.hidden, true);
assert.equal(notice.textContent, '');
""")


def test_stopped_line_clears_and_restart_line_returns_after_an_answer() -> None:
    _node("""
const identity = { name: 'demo', remote: 'github.com/org/demo', restart_needed: true };
let offline = false;
const { doc, intervals } = await openPage({
  hash: '#/now',
  projects: [{ name: 'demo', path: '/tmp/demo', current: true }],
  identityHandler: () => offline ? Promise.reject(new Error('offline')) : jsonResponse(identity),
});
const notice = doc.getElementById('update-notice');
const dashboardTimer = [...intervals.values()].find((entry) => entry.fn.name === 'checkDashboard');
const restartText = 'snodo was updated. Restart the dashboard to use the new version.';
const stoppedText = 'This dashboard has stopped. Start it again with snodo dashboard --web.';
assert.equal(notice.textContent, restartText);

offline = true;
dashboardTimer.fn();
await flush();
dashboardTimer.fn();
await flush();
assert.equal(notice.textContent, stoppedText);

offline = false;
dashboardTimer.fn();
await flush();
assert.equal(notice.textContent, restartText);

identity.restart_needed = false;
dashboardTimer.fn();
await flush();
assert.equal(notice.hidden, true);
assert.equal(notice.textContent, '');

offline = true;
dashboardTimer.fn();
await flush();
dashboardTimer.fn();
await flush();
assert.equal(notice.textContent, stoppedText);

offline = false;
dashboardTimer.fn();
await flush();
assert.equal(notice.hidden, true);
assert.equal(notice.textContent, '');
""")


def test_stopped_line_is_shared_by_every_view_and_hidden_tabs_do_not_poll_faster() -> None:
    _node("""
for (const name of ['now', 'delivery', 'stats', 'gates', 'plans', 'plan', 'mail', 'protocol', 'config', 'chat', 'start']) {
  let offline = false;
  const identity = { name: 'demo', remote: 'github.com/org/demo', restart_needed: false };
  const { doc, intervals, fetchCalls } = await openPage({
    hash: '#/' + name,
    projects: [{ name: 'demo', path: '/tmp/demo', current: true }],
    identityHandler: () => offline ? Promise.reject(new Error('offline')) : jsonResponse(identity),
  });
  const dashboardTimer = [...intervals.values()].find((entry) => entry.fn.name === 'checkDashboard');
  assert.ok(dashboardTimer, name);
  const notice = doc.getElementById('update-notice');
  doc.hidden = true;
  const before = fetchCalls.filter((url) => url === '/api/identity').length;
  dashboardTimer.fn();
  await flush();
  assert.equal(fetchCalls.filter((url) => url === '/api/identity').length, before, name);
  doc.hidden = false;
  offline = true;
  dashboardTimer.fn();
  await flush();
  dashboardTimer.fn();
  await flush();
  assert.equal(notice.hidden, false, name);
  assert.equal(notice.textContent, 'This dashboard has stopped. Start it again with snodo dashboard --web.', name);
}
""")
