from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).parents[2]
SOURCE = ROOT / "snodo" / "web" / "static" / "protocol-validators.js"


def test_open_validator_editor_uses_mockup_structure_and_safe_dom() -> None:
    source = SOURCE.read_text()
    assert "innerHTML" not in source
    assert "insertAdjacentHTML" not in source
    for class_name in ("edit", "fields", "seg", "on", "crit", "mod", "textarea", "x", "btn"):
        assert f'"{class_name}"' in source or f'`{class_name}' in source
    for label in ("Type", "Phase", "Severity cap", "Tools (read-only)", "Criteria", "+ Add criterion"):
        assert label in source
    assert '"pre_execute", "post_execute"' in source
    assert '"none", ...SEVERITIES' in source
    assert 'tools.value.split(",")' in source
    assert '"×"' in source
    assert '"Remove from" : "Add to"' in source


def test_editor_updates_shared_working_copy_without_recreating_active_input() -> None:
    source = SOURCE.read_text()
    assert "validator.criteria[index] = area.value" in source
    assert "validator.tools = tools.value" in source
    assert "validator[control.dataset.f]" in source
    assert "mode.validators.splice(index, 1)" in source
    assert "mode.validators.push(validator.id)" in source
    assert "existing.contains(focused)" in source
    assert "replacement.replaceWith(focused)" in source
    assert "criterion !== (original.criteria || [])[index]" in source


def test_empty_criterion_is_flagged_and_focus_lookup_is_row_scoped() -> None:
    source = SOURCE.read_text()
    assert 'area.setAttribute("aria-invalid", String(empty))' in source
    assert 'Criterion must not be empty' in source
    assert 'state.problems = (state.validators || []).flatMap' in source
    assert 'criterion_index: criterionIndex' in source
    assert 'focused.closest("[data-edit]")' in source
    assert 'edit?.querySelector(selector)' in source
    assert "current?.querySelector(`textarea[data-criterion=" in source


PROTOCOL = ROOT / "snodo" / "web" / "static" / "protocol.js"


def test_page_scalar_drafts_become_edits_after_validator_edits() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise protocol state"
    harness = r"""
const assert = require('node:assert/strict');
global.window = {};
global.document = {};
eval(process.argv[1]);
const api = window.snodoProtocol;
let notified = 0;
api.subscribe(() => { notified += 1; });
const validators = [{ id: 'gate', type: 'quality', phase: 'post_execute', severity_cap: 'none', tools: [], criteria: ['one'] }];
const execution = {
  max_retries: 3, branch_ttl_days: 7, max_recovery_depth: 3, max_total_fix_attempts: 10,
  branch_prefix: 'task', base_branch: null, parallel_runs: 1, non_blocking: false,
};
api.state.original = { execution, validators };
api.state.validators = JSON.parse(JSON.stringify(validators));
assert.deepEqual(api.state.scalars, {});
assert.deepEqual(api.changes(), []);
api.setScalar('execution.max_retries', '5');
assert.equal(notified, 1);
assert.deepEqual(api.changes(), [{ section: 'execution', field: 'max_retries', value: 5 }]);
api.setScalar('execution.max_retries', '3');
assert.deepEqual(api.changes(), []);
api.setScalar('queue.parallel_runs', '2');
api.setScalar('queue.non_blocking', true);
api.setScalar('execution.branch_prefix', '');
api.setScalar('execution.base_branch', '');
api.state.validators[0].criteria[0] = 'two';
assert.deepEqual(api.changes(), [
  { validator_id: 'gate', criteria: ['two'] },
  { section: 'queue', field: 'parallel_runs', value: 2 },
  { section: 'queue', field: 'non_blocking', value: true },
  { section: 'execution', field: 'branch_prefix', value: null },
]);
assert.equal(api.isChanged('gate'), true);
api.clearScalars();
assert.deepEqual(api.state.scalars, {});
assert.deepEqual(api.changes(), [{ validator_id: 'gate', criteria: ['two'] }]);
api.state.original.execution.base_branch = 'main';
api.setScalar('execution.base_branch', '');
assert.deepEqual(api.changes().at(-1), { section: 'execution', field: 'base_branch', value: null });
api.clearScalars();
assert.deepEqual(api.state.scalars, {});
"""
    result = subprocess.run([node, "-e", harness, PROTOCOL.read_text(encoding="utf-8")], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_reload_and_backup_restore_reset_scalar_overrides() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise protocol state"
    harness = r"""
const assert = require('node:assert/strict');
(async () => {
class E {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.className = ''; this.textContent = '';
    this.listeners = {}; this.attrs = {}; this.parent = null;
  }
  append(...nodes) { for (const node of nodes) { this.children.push(node); if (node && typeof node === 'object') node.parent = this; } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((node) => node !== this); this.parent = null; }
  replaceWith(node) { if (!this.parent) return; const index = this.parent.children.indexOf(this); this.parent.children[index] = node; node.parent = this.parent; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  setAttribute(name, value) { this.attrs[name] = value; }
  querySelector(selector) {
    if (!selector || !selector.startsWith('.')) return null;
    const cls = selector.slice(1);
    return flatten(this).slice(1).find((node) => (node.className || '').split(' ').includes(cls)) || null;
  }
  click() { return this.listeners.click?.(); }
}
function flatten(node) { return [node, ...((node && node.children) || []).flatMap(flatten)]; }
global.document = { createElement: (tag) => new E(tag), createTextNode: (text) => ({ textContent: text }) };
global.window = {};
eval(process.argv[1]);
const api = window.snodoProtocol;
const root = new E('root');
const data = () => ({
  etag: 'etag-1', page_token: 'token-1', protocol: { name: 'Example', version: '1.2' },
  validators: [{ id: 'gate', type: 'quality', phase: 'post_execute', severity_cap: 'none', tools: [], criteria: ['one'] }],
  execution: {
    max_retries: 3, branch_ttl_days: 7, max_recovery_depth: 3, max_total_fix_attempts: 10,
    branch_prefix: 'task', base_branch: null, parallel_runs: 1, non_blocking: false,
  },
  rules: [],
});
api.state.project = 'demo';
api.state.projects = [{ name: 'demo' }];
let responses = [];
global.fetch = async (url, opts = {}) => {
  const item = responses.shift();
  if (!item) throw new Error('unexpected fetch ' + url);
  return { ok: item.ok !== false, json: async () => item.body };
};
responses.push({ body: data() });
await window.snodoViews.protocol(root);
assert.deepEqual(api.state.scalars, {});
api.setScalar('execution.max_retries', '6');
api.setScalar('queue.non_blocking', true);
assert.equal(api.changes().length, 2);
api.state.loaded = false;
responses.push({ body: data() });
await window.snodoViews.protocol(root);
assert.deepEqual(api.state.scalars, {});
assert.deepEqual(api.changes(), []);
api.setScalar('execution.max_retries', '8');
const backupsButton = () => flatten(root).find((node) => node.tagName === 'button' && node.textContent === 'Backups');
const restoreButton = () => flatten(root).find((node) => node.tagName === 'button' && node.textContent === 'Restore');
responses.push({ body: [{ name: 'protocol.yml.bak-new', size: 100, modified: '2026-12-17T10:00:00Z' }] });
await backupsButton().click();
assert.ok(restoreButton());
global.window.confirm = () => true;
responses.push({ body: { ...data(), etag: 'etag-2', page_token: 'token-2', backup: 'protocol.yml.bak-before' } });
await restoreButton().click();
assert.deepEqual(api.state.scalars, {});
assert.deepEqual(api.changes(), []);
assert.equal(api.state.data.etag, 'etag-2');
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run([node, "-e", harness, PROTOCOL.read_text(encoding="utf-8")], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
