from pathlib import Path
import re
import json
import shutil
import subprocess


ROOT = Path(__file__).parents[2]
STATIC = ROOT / "snodo" / "web" / "static"


def test_protocol_shell_links_view_assets_and_tab() -> None:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'data-view="protocol" data-hash="#/protocol">Protocol</button>' in html
    assert 'id="protocol-view"' in html
    assert 'href="/static/protocol.css"' in html
    for name in ("protocol", "protocol-tiles", "protocol-pipeline", "protocol-validators", "protocol-execution", "protocol-savebar"):
        assert f'src="/static/{name}.js"' in html


def test_protocol_shell_theme_tokens_are_defined_for_both_themes() -> None:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for token in ("--automated", "--automated-dim", "--automated-border", "--serif", "--body"):
        assert html.count(token) >= 3
    style = html.split("<style>", 1)[1].split("</style>", 1)[0]
    outside_tokens = re.sub(r"--[\w-]+\s*:[^;]*#[0-9a-fA-F]{3,8}[^;]*;", "", style)
    assert re.search(r"#[0-9a-fA-F]{3,8}\b", outside_tokens) is None
    assert "fonts.googleapis.com" not in html
    assert "https://" not in html


def test_protocol_state_change_list_tracks_changed_fields() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise protocol state"
    source = (STATIC / "protocol.js").read_text(encoding="utf-8")
    harness = r"""
 global.window = {};
 global.document = {};
 eval(process.argv[1]);
 const api = window.snodoProtocol;
 api.state.original = { validators: [{id:'gate',type:'quality',phase:'post_execute',severity_cap:'none',tools:[],criteria:['one']}] };
 api.state.validators = JSON.parse(JSON.stringify(api.state.original.validators));
 const untouched = api.changes();
 api.state.validators[0].type = 'testing';
 api.state.validators[0].criteria[0] = 'two';
 console.log(JSON.stringify({untouched, changes:api.changes()}));
 """
    result = subprocess.run([node, "-e", harness, source], check=True, capture_output=True, text=True)
    assert result.stdout == '{"untouched":[],"changes":[{"validator_id":"gate","type":"testing"},{"validator_id":"gate","criteria":["two"]}]}\n'


def test_protocol_scripts_use_safe_dom_and_register_ordered_sections() -> None:
    names = ("tiles", "pipeline", "validators", "execution", "savebar")
    for name in names:
        source = (STATIC / f"protocol-{name}.js").read_text(encoding="utf-8")
        assert "registerRenderer" in source
        assert "innerHTML" not in source
        assert "insertAdjacentHTML" not in source
    source = (STATIC / "protocol.js").read_text(encoding="utf-8")
    assert '`/api/protocol${query}`' in source
    assert '"Protocol"' in source
    assert '"Reads .snodo/protocol.yml"' in source
    assert '"Reload from disk"' in source
    assert "innerHTML" not in source
    assert "insertAdjacentHTML" not in source


def test_protocol_navigation_shows_protocol_container() -> None:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert 'view.hidden = view.id !== (name === "protocol" ? "protocol-view" : `view-${name}`);' in html


def test_protocol_head_renders_mockup_classes_and_copy() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise protocol rendering"
    source = (STATIC / "protocol.js").read_text(encoding="utf-8")
    harness = r"""
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.className = ""; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute() {}
  addEventListener() {}
}
global.document = { createElement: (tag) => new Element(tag), createTextNode: (text) => ({textContent:text}) };
global.window = {};
eval(process.argv[1]);
const api = window.snodoProtocol;
api.state.data = {protocol:{name:"Example",version:"1.2"}};
const root = new Element("div");
api.renderHead(root);
function flatten(node) { return [node, ...(node.children || []).flatMap(flatten)]; }
const nodes = flatten(root);
console.log(JSON.stringify({classes:nodes.map(n=>n.className).filter(Boolean), text:nodes.map(n=>n.textContent).filter(Boolean)}));
"""
    result = subprocess.run([node, "-e", harness, source], check=True, capture_output=True, text=True)
    rendered = json.loads(result.stdout)
    assert {"head", "eyebrow", "live", "dot", "pill pass", "btn"} <= set(rendered["classes"])
    assert "Example · v1.2" in rendered["text"]
    assert "Protocol" in rendered["text"]
    assert "Reads .snodo/protocol.yml" in rendered["text"]
    assert "schema valid" in rendered["text"]
    assert "Reload from disk" in rendered["text"]


def test_protocol_section_scripts_register_in_shell_order() -> None:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    names = ("tiles", "pipeline", "validators", "execution", "savebar")
    positions = [html.index(f'/static/protocol-{name}.js') for name in names]
    assert positions == sorted(positions)
    for name in names:
        source = (STATIC / f"protocol-{name}.js").read_text(encoding="utf-8")
        assert "api.registerRenderer(render)" in source


def test_protocol_page_follows_the_chosen_project_without_its_own_selection() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the protocol page"
    source = (STATIC / "protocol.js").read_text(encoding="utf-8")
    harness = r"""
const assert = require('node:assert/strict');
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.className = ""; this.textContent = ""; this.attrs = {}; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener() {}
  querySelector() { return null; }
}
function flatten(node) { return [node, ...((node && node.children) || []).flatMap(flatten)]; }
const makeChoice = (initial, names) => {
  let selected = initial;
  const listeners = [];
  return {
    chosen: () => selected,
    choose(value) {
      if (!names.includes(value) || value === selected) return;
      selected = value;
      listeners.slice().forEach((fn) => fn(selected));
    },
    onChange(fn) { listeners.push(fn); },
  };
};
const flush = async () => { for (let i = 0; i < 20; i += 1) await new Promise((resolve) => setImmediate(resolve)); };
const choice = makeChoice('alpha', ['alpha', 'beta']);
const urls = [];
const dataFor = (project) => ({
  etag: `etag-${project}`, page_token: `token-${project}`,
  protocol: { name: project === 'alpha' ? 'Alpha' : 'Beta', version: '1.0' },
  validators: [{ id: 'gate', type: 'quality', phase: 'post_execute', severity_cap: 'none', tools: [], criteria: ['one'] }],
  execution: { max_retries: 3, branch_ttl_days: 7, max_recovery_depth: 3, max_total_fix_attempts: 10, branch_prefix: 'task', base_branch: null, parallel_runs: 1, non_blocking: false },
  rules: [],
});
let confirmations = [];
global.window = { snodoProject: choice, confirm: (message) => { confirmations.push(message); return false; } };
global.document = { createElement: (tag) => new Element(tag), createTextNode: (text) => ({ textContent: text }) };
global.fetch = async (url) => {
  urls.push(String(url));
  const parsed = new URL('http://local' + url);
  if (parsed.pathname === '/api/protocol/proposal') return { ok: true, json: async () => null };
  if (parsed.pathname === '/api/protocol') {
    const project = parsed.searchParams.get('project');
    return { ok: true, json: async () => dataFor(project) };
  }
  return { ok: false, json: async () => ({}) };
};
eval(process.argv[1]);
const api = window.snodoProtocol;
(async () => {
  const root = new Element('main');
  await window.snodoViews.protocol(root);
  assert.equal(api.state.project, 'alpha');
  assert.equal(urls[0], '/api/protocol?project=alpha');
  const nodes = flatten(root);
  assert.ok(!nodes.some((node) => node.tagName === 'select'));
  assert.ok(nodes.some((node) => node.textContent === 'Alpha · v1.0'));

  api.state.validators[0].criteria[0] = 'changed';
  api.notify();
  assert.equal(api.changes().length, 1);
  choice.choose('beta');
  await flush();
  assert.equal(confirmations.length, 1);
  assert.ok(confirmations[0].includes('unsaved'));
  assert.equal(choice.chosen(), 'alpha');
  assert.equal(api.state.project, 'alpha');
  assert.equal(api.state.data.protocol.name, 'Alpha');
  assert.equal(api.changes().length, 1);
  assert.ok(!urls.some((url) => url.includes('project=beta')));

  window.confirm = (message) => { confirmations.push(message); return true; };
  choice.choose('beta');
  await flush();
  assert.equal(api.state.project, 'beta');
  assert.equal(api.state.data.protocol.name, 'Beta');
  assert.equal(api.state.data.etag, 'etag-beta');
  assert.deepEqual(api.changes(), []);
  assert.ok(urls.includes('/api/protocol?project=beta'));

  const before = confirmations.length;
  window.confirm = (message) => { confirmations.push(message); return true; };
  choice.choose('alpha');
  await flush();
  assert.equal(confirmations.length, before, 'a clean protocol switches without asking');
  assert.equal(api.state.project, 'alpha');
  assert.equal(api.state.data.protocol.name, 'Alpha');
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run([node, "-e", harness, source], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_protocol_page_with_all_projects_asks_for_one_and_sends_no_protocol_request() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the protocol page"
    source = (STATIC / "protocol.js").read_text(encoding="utf-8")
    harness = r"""
const assert = require('node:assert/strict');
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.className = ""; this.textContent = ""; this.attrs = {}; this.listeners = {}; this.type = ""; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener(name, fn) { this.listeners[name] = (this.listeners[name] || []).concat(fn); }
  querySelector() { return null; }
  click() { (this.listeners.click || []).forEach((fn) => fn()); }
}
function flatten(node) { return [node, ...((node && node.children) || []).flatMap(flatten)]; }
const projects = [{ name: 'alpha' }, { name: 'beta' }, { name: 'gamma' }];
let selected = '';
const listeners = [];
const choice = {
  isAll: () => selected === '' && projects.length > 1,
  chosen: () => selected,
  choose(value) {
    if (value !== '' && !projects.some((project) => project.name === value)) return;
    if (value === selected) return;
    selected = value;
    listeners.slice().forEach((fn) => fn(selected));
  },
  load: async () => projects,
  onChange(fn) { listeners.push(fn); },
  query: () => (selected ? `project=${encodeURIComponent(selected)}` : ''),
};
const flush = async () => { for (let i = 0; i < 20; i += 1) await new Promise((resolve) => setImmediate(resolve)); };
const confirmations = [];
global.window = { snodoProject: choice, confirm: (message) => { confirmations.push(message); return false; } };
global.document = {
  createElement: (tag) => new Element(tag),
  createDocumentFragment: () => new Element('fragment'),
  createTextNode: (text) => ({ textContent: text }),
};
const dataFor = (project) => ({
  etag: `etag-${project}`, page_token: `token-${project}`,
  protocol: { name: project === 'alpha' ? 'Alpha' : 'Beta', version: '1.0' },
  validators: [{ id: 'gate', type: 'quality', phase: 'post_execute', severity_cap: 'none', tools: [], criteria: ['one'] }],
  execution: { max_retries: 3, branch_ttl_days: 7, max_recovery_depth: 3, max_total_fix_attempts: 10, branch_prefix: 'task', base_branch: null, parallel_runs: 1, non_blocking: false },
  rules: [],
});
const urls = [];
global.fetch = async (url) => {
  urls.push(String(url));
  const parsed = new URL('http://local' + url);
  if (parsed.pathname === '/api/protocol/proposal') return { ok: true, json: async () => null };
  if (parsed.pathname === '/api/protocol') {
    const project = parsed.searchParams.get('project');
    assert.ok(project, 'a protocol request must name its project');
    return { ok: true, json: async () => dataFor(project) };
  }
  return { ok: false, json: async () => ({}) };
};
eval(process.argv[1]);
const api = window.snodoProtocol;
(async () => {
  const root = new Element('main');
  await window.snodoViews.protocol(root);
  await flush();
  assert.equal(api.state.project, '');
  assert.equal(api.state.data, null);
  assert.equal(api.state.original, null);
  assert.deepEqual(urls, []);
  let nodes = flatten(root);
  assert.ok(nodes.some((node) => node.textContent === 'Choose a project to see its protocol.'));
  let buttons = nodes.filter((node) => node.tagName === 'button');
  assert.deepEqual(buttons.map((button) => button.textContent), ['alpha', 'beta', 'gamma']);

  buttons.find((button) => button.textContent === 'beta').click();
  await flush();
  assert.equal(choice.chosen(), 'beta');
  assert.equal(api.state.project, 'beta');
  assert.equal(api.state.data.protocol.name, 'Beta');
  assert.ok(urls.includes('/api/protocol?project=beta'));

  api.state.validators[0].criteria[0] = 'changed';
  api.notify();
  assert.equal(api.changes().length, 1);
  choice.choose('');
  await flush();
  assert.equal(confirmations.length, 1);
  assert.ok(confirmations[0].includes('unsaved'));
  assert.equal(choice.chosen(), 'beta');
  assert.equal(api.state.project, 'beta');
  assert.equal(api.state.data.protocol.name, 'Beta');
  assert.equal(api.changes().length, 1);

  const askedBefore = urls.length;
  window.confirm = (message) => { confirmations.push(message); return true; };
  choice.choose('');
  await flush();
  assert.equal(api.state.project, '');
  assert.equal(api.state.data, null);
  assert.equal(api.state.original, null);
  assert.deepEqual(api.changes(), []);
  nodes = flatten(root);
  assert.ok(nodes.some((node) => node.textContent === 'Choose a project to see its protocol.'));
  buttons = nodes.filter((node) => node.tagName === 'button');
  assert.deepEqual(buttons.map((button) => button.textContent), ['alpha', 'beta', 'gamma']);
  assert.ok(!urls.slice(askedBefore).some((url) => new URL('http://local' + url).pathname.startsWith('/api/protocol')));
  assert.ok(!urls.some((url) => {
    const parsed = new URL('http://local' + url);
    return parsed.pathname.startsWith('/api/protocol') && !parsed.searchParams.get('project');
  }));
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run([node, "-e", harness, source], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_protocol_page_without_the_choice_uses_the_first_project() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the protocol page"
    source = (STATIC / "protocol.js").read_text(encoding="utf-8")
    harness = r"""
const assert = require('node:assert/strict');
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.className = ""; this.textContent = ""; this.attrs = {}; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener() {}
  querySelector() { return null; }
}
const urls = [];
global.window = {};
global.document = { createElement: (tag) => new Element(tag), createTextNode: (text) => ({ textContent: text }) };
global.fetch = async (url) => {
  urls.push(String(url));
  if (url === '/api/projects') return { ok: true, json: async () => [{ name: 'first' }, { name: 'second' }] };
  if (url.startsWith('/api/protocol/proposal')) return { ok: true, json: async () => null };
  if (url.startsWith('/api/protocol?')) return { ok: true, json: async () => ({
    etag: 'etag', page_token: 'token', protocol: { name: 'First', version: '1.0' },
    validators: [], execution: {}, rules: [],
  }) };
  return { ok: false, json: async () => ({}) };
};
eval(process.argv[1]);
const api = window.snodoProtocol;
(async () => {
  const root = new Element('main');
  await window.snodoViews.protocol(root);
  assert.equal(api.state.project, 'first');
  assert.equal(urls[0], '/api/projects');
  assert.ok(urls.includes('/api/protocol?project=first'));
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run([node, "-e", harness, source], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_protocol_all_projects_buttons_distinguish_same_folder_names_like_the_selection() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the protocol page"
    source = (STATIC / "protocol.js").read_text(encoding="utf-8")
    harness = r"""
const assert = require('node:assert/strict');
class Element {
  constructor(tag) { this.tagName = tag; this.children = []; this.className = ""; this.textContent = ""; this.attrs = {}; this.listeners = {}; this.type = ""; }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener(name, fn) { this.listeners[name] = (this.listeners[name] || []).concat(fn); }
  querySelector() { return null; }
}
function flatten(node) { return [node, ...((node && node.children) || []).flatMap(flatten)]; }
const projects = [
  { name: 'shop', path: 'one/shop' },
  { name: 'shop', path: 'two/shop' },
  { name: 'alpha', path: 'alpha' },
  { name: 'beta', path: 'beta' },
];
let selected = '';
const listeners = [];
const choice = {
  isAll: () => selected === '' && projects.length > 1,
  chosen: () => selected,
  choose(value) {
    if (value !== '' && !projects.some((project) => project.path === value || project.name === value)) return;
    if (value === selected) return;
    selected = value;
    listeners.slice().forEach((fn) => fn(selected));
  },
  load: async () => projects,
  onChange(fn) { listeners.push(fn); },
};
global.window = { snodoProject: choice };
global.document = {
  createElement: (tag) => new Element(tag),
  createDocumentFragment: () => new Element('fragment'),
  createTextNode: (text) => ({ textContent: text }),
};
global.fetch = async () => { throw new Error('no request expected while all projects are chosen'); };
eval(process.argv[1]);
(async () => {
  const root = new Element('main');
  await window.snodoViews.protocol(root);
  const buttons = flatten(root).filter((node) => node.tagName === 'button');
  assert.deepEqual(buttons.map((button) => button.textContent), ['one/shop', 'two/shop', 'alpha', 'beta']);
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run([node, "-e", harness, source], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
