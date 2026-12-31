"""Node tests for the dashboard's shared project choice."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).parents[2]
SCRIPT = ROOT / "snodo" / "web" / "static" / "project-choice.js"

PRELUDE = r"""
const assert = require('node:assert/strict');
const SOURCE = %s;

const makeStorage = (initial = {}) => {
  const map = new Map(Object.entries(initial));
  return {
    map,
    getItem(key) { return map.has(key) ? map.get(key) : null; },
    setItem(key, value) { map.set(key, String(value)); },
    removeItem(key) { map.delete(key); },
  };
};

const jsonResponse = (value, ok = true, status = 200) => ({
  ok,
  status,
  json: async () => value,
});

const fetchCalls = [];
let fetchHandler = async () => jsonResponse([]);
global.fetch = (url) => {
  fetchCalls.push(String(url));
  try {
    return Promise.resolve(fetchHandler(String(url)));
  } catch (error) {
    return Promise.reject(error);
  }
};

const openPage = ({ hash = '#/plan?plan=cart', session = makeStorage(), local = makeStorage(), windowExtra = {} } = {}) => {
  global.window = {
    location: { hash },
    sessionStorage: session,
    localStorage: local,
    ...windowExtra,
  };
  eval(SOURCE);
  return { api: window.snodoProject, session, local };
};

const PROJECTS = [
  { name: 'alpha', path: '/work/alpha', current: false },
  { name: 'beta', path: '/work/beta', current: false },
  { name: 'gamma', path: '/work/gamma', current: false },
];

const loadProjects = async (projects, options) => {
  fetchHandler = async () => jsonResponse(projects);
  const page = openPage(options);
  await page.api.load();
  return page;
};
"""


def _node(body: str) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the project choice"
    source = json.dumps(SCRIPT.read_text(encoding="utf-8"))
    harness = (
        (PRELUDE % source)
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


def test_project_choice_exposes_only_the_five_functions() -> None:
    _node("""
const { api } = openPage();
assert.deepEqual(
  Object.keys(api).sort(),
  ['choose', 'chosen', 'load', 'onChange', 'query'],
);
for (const name of Object.keys(api)) assert.equal(typeof api[name], 'function');
assert.equal(api.chosen(), '');
""")


def test_load_reads_projects_once_and_retries_after_failure() -> None:
    _node("""
let attempts = 0;
fetchHandler = async (url) => {
  attempts += 1;
  if (attempts === 1) throw new Error('offline');
  return jsonResponse(PROJECTS);
};
const { api } = openPage();
await assert.rejects(api.load(), /offline/);
assert.equal(fetchCalls.length, 1);
assert.deepEqual(await api.load(), PROJECTS);
assert.equal(fetchCalls.length, 2);
assert.equal(fetchCalls[0], '/api/projects');
assert.deepEqual(await api.load(), PROJECTS);
assert.equal(fetchCalls.length, 2);
""")


def test_load_retries_after_a_bad_response() -> None:
    _node("""
let attempts = 0;
fetchHandler = async () => {
  attempts += 1;
  if (attempts === 1) return jsonResponse({ error: 'bad' }, false, 500);
  return jsonResponse(PROJECTS);
};
const { api } = openPage();
await assert.rejects(api.load());
assert.deepEqual(await api.load(), PROJECTS);
assert.equal(fetchCalls.length, 2);
""")


def test_first_choice_falls_back_to_the_first_project() -> None:
    _node("""
const { api } = await loadProjects(PROJECTS);
assert.equal(api.chosen(), 'alpha');
""")


def test_last_choice_in_browser_beats_the_first_project() -> None:
    _node("""
const session = makeStorage({'snodo-project': 'gone'});
const local = makeStorage({'snodo-project-last': 'gamma'});
const { api } = await loadProjects(PROJECTS, { session, local });
assert.equal(api.chosen(), 'gamma');
""")


def test_current_project_beats_the_last_choice_in_browser() -> None:
    _node("""
const projects = [
  { name: 'alpha', path: '/work/alpha' },
  { name: 'beta', path: '/work/beta', current: true },
  { name: 'gamma', path: '/work/gamma' },
];
const session = makeStorage();
const local = makeStorage({'snodo-project-last': 'gamma'});
const { api } = await loadProjects(projects, { session, local });
assert.equal(api.chosen(), 'beta');
""")


def test_choice_in_this_tab_beats_the_current_project() -> None:
    _node("""
const projects = [
  { name: 'alpha', path: '/work/alpha' },
  { name: 'beta', path: '/work/beta', current: true },
  { name: 'gamma', path: '/work/gamma' },
];
const session = makeStorage({'snodo-project': 'gamma'});
const local = makeStorage({'snodo-project-last': 'alpha'});
const { api } = await loadProjects(projects, { session, local });
assert.equal(api.chosen(), 'gamma');
""")


def test_address_project_beats_the_tab_choice_and_unknown_address_is_ignored() -> None:
    _node("""
const projects = [
  { name: 'alpha', path: '/work/alpha', current: true },
  { name: 'beta', path: '/work/beta' },
  { name: 'gamma', path: '/work/gamma' },
];
const session = makeStorage({'snodo-project': 'gamma'});
const local = makeStorage({'snodo-project-last': 'alpha'});
const addressed = await loadProjects(projects, {
  hash: '#/plan?project=beta&plan=cart',
  session,
  local,
});
assert.equal(addressed.api.chosen(), 'beta');

const unknown = await loadProjects(projects, {
  hash: '#/plan?project=nowhere&plan=cart',
  session: makeStorage({'snodo-project': 'gamma'}),
  local,
});
assert.equal(unknown.api.chosen(), 'gamma');

const stale = await loadProjects(projects, {
  hash: '#/plan?project=nowhere',
  session: makeStorage({'snodo-project': 'retired'}),
  local: makeStorage({'snodo-project-last': 'also-retired'}),
});
assert.equal(stale.api.chosen(), 'alpha');
""")


def test_a_choice_made_in_this_tab_is_used_after_the_address_is_gone() -> None:
    _node("""
const session = makeStorage();
const local = makeStorage();
const first = await loadProjects(PROJECTS, { session, local });
first.api.choose('gamma');
assert.equal(first.api.chosen(), 'gamma');
assert.equal(session.getItem('snodo-project'), 'gamma');
assert.equal(local.getItem('snodo-project-last'), 'gamma');

const next = await loadProjects(PROJECTS, { hash: '#/plans', session, local });
assert.equal(next.api.chosen(), 'gamma');
""")


def test_two_projects_with_the_same_name_use_their_full_path() -> None:
    _node("""
const projects = [
  { name: 'shop', path: '/one/shop', current: true },
  { name: 'shop', path: '/two/shop' },
  { name: 'other', path: '/work/other' },
];
const { api } = await loadProjects(projects, { hash: '#/plans' });
assert.equal(api.chosen(), '/one/shop');
assert.equal(api.query({ plan: 'cart' }), 'project=%2Fone%2Fshop&plan=cart');

api.choose('/two/shop');
assert.equal(api.chosen(), '/two/shop');
assert.equal(api.query({ plan: 'cart' }), 'project=%2Ftwo%2Fshop&plan=cart');

api.choose('shop');
assert.equal(api.chosen(), '/two/shop');

api.choose('other');
assert.equal(api.chosen(), 'other');
assert.equal(api.query({ plan: 'cart' }), 'project=other&plan=cart');
""")


def test_query_encodes_project_and_given_values() -> None:
    _node("""
const { api } = await loadProjects(PROJECTS);
const text = api.query({ plan: 'a b/c', filter: 'now&then' });
assert.equal(text, 'project=alpha&plan=a+b%2Fc&filter=now%26then');
const parsed = new URLSearchParams(text);
assert.equal(parsed.get('project'), 'alpha');
assert.equal(parsed.get('plan'), 'a b/c');
assert.equal(parsed.get('filter'), 'now&then');
""")


def test_storage_that_throws_or_is_missing_does_not_break_the_page() -> None:
    _node("""
const throwing = {
  getItem() { throw new Error('storage refused'); },
  setItem() { throw new Error('storage refused'); },
};
const { api } = await loadProjects(
  [
    { name: 'alpha', path: '/work/alpha', current: true },
    { name: 'beta', path: '/work/beta' },
  ],
  { session: throwing, local: throwing },
);
assert.equal(api.chosen(), 'alpha');
api.choose('beta');
assert.equal(api.chosen(), 'beta');

fetchHandler = async () => jsonResponse(PROJECTS);
global.window = { location: { hash: '#/plans' } };
Object.defineProperty(global.window, 'sessionStorage', {
  get() { throw new Error('storage refused'); },
});
Object.defineProperty(global.window, 'localStorage', {
  get() { throw new Error('storage refused'); },
});
eval(SOURCE);
const missing = window.snodoProject;
assert.deepEqual(await missing.load(), PROJECTS);
assert.equal(missing.chosen(), 'alpha');
missing.choose('gamma');
assert.equal(missing.chosen(), 'gamma');

fetchHandler = async () => jsonResponse(PROJECTS);
global.window = { location: { hash: '#/plans' } };
eval(SOURCE);
const absent = window.snodoProject;
await absent.load();
assert.equal(absent.chosen(), 'alpha');
absent.choose('beta');
assert.equal(absent.chosen(), 'beta');
""")


def test_on_change_is_called_only_after_a_real_change() -> None:
    _node("""
const session = makeStorage();
const local = makeStorage();
const { api } = await loadProjects(PROJECTS, { session, local });
const seen = [];
api.onChange((value) => seen.push([value, api.chosen()]));

api.choose('beta');
assert.deepEqual(seen, [['beta', 'beta']]);

api.choose('beta');
assert.deepEqual(seen, [['beta', 'beta']]);

api.choose('unknown');
assert.equal(api.chosen(), 'beta');
assert.deepEqual(seen, [['beta', 'beta']]);

api.choose('/work/alpha');
assert.equal(api.chosen(), 'alpha');
assert.deepEqual(seen, [['beta', 'beta'], ['alpha', 'alpha']]);
""")
