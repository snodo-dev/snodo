"""Node and static tests for the getting-started model panels."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).parents[2]
STATIC = ROOT / "snodo" / "web" / "static"
SCRIPT = STATIC / "start-models.js"
PARTS = STATIC / "start-parts.js"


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
    this.selected = false;
    this.href = '';
    this.disabled = false;
    this.focused = false;
    this.listeners = {};
    this.attrs = {};
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return this.attrs[name]; }
  focus() { this.focused = true; }
  click() {
    if (this.disabled) return undefined;
    return this.listeners.click
      ? this.listeners.click({ type: 'click', target: this })
      : undefined;
  }
}

const textNode = (text) => {
  const node = new E('#text');
  node.textContent = String(text);
  return node;
};
global.document = {
  createElement: (tag) => new E(tag),
  createTextNode: (text) => textNode(text),
  createDocumentFragment: () => new E('#fragment'),
};
global.window = { snodoStart: {} };
const setNavigator = (value) => Object.defineProperty(global, 'navigator', {
  value,
  configurable: true,
  writable: true,
});
setNavigator({});
global.setTimeout = () => 0;
global.clearTimeout = () => {};

eval(process.argv[1]);
eval(process.argv[2]);

const start = window.snodoStart;
const all = (node) => [node, ...((node.children || []).flatMap(all))];
const text = (node) => node.textContent + (node.children || []).map(text).join('');
const find = (node, pred) => all(node).find(pred);
const findAll = (node, pred) => all(node).filter(pred);
const byText = (root, tag, label) =>
  find(root, (item) => item.tagName === tag && text(item) === label);
const buttonByText = (root, label) => byText(root, 'button', label);
const assertNoBracketedRoleModel = (root) => {
  const full = text(root);
  for (const role of ['Writes the code', 'Checks the work', 'Sorts the work', 'Looks around the code']) {
    assert.ok(!new RegExp(role + ' \\([^)]+\\)').test(full), full);
  }
};
const codeTexts = (root) =>
  findAll(root, (item) => item.tagName === 'code').map((item) => text(item));
const selects = (root) => findAll(root, (item) => item.tagName === 'select');

const sampleData = () => ({
  access: {
    free: [
      {
        name: 'nvidia',
        label: 'NVIDIA',
        key_url: 'https://build.nvidia.com',
        limits: 'NVIDIA offers these models for testing and evaluation, and may record what you send. A starter project is a good first choice.',
      },
      {
        name: 'openrouter',
        label: 'OpenRouter',
        key_url: 'https://openrouter.ai/keys',
        limits: 'OpenRouter limits its free models to a number of requests a day, and a larger task can use that up.',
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
    chosen: false,
    answered_before: false,
  },
});

const answeredRoles = () => ([
  { role: 'coder', label: 'Writes the code', model: 'nvidia/a', answered: true, sentence: '', needed: true },
  { role: 'validator', label: 'Checks the work', model: 'nvidia/a', answered: true, sentence: '', needed: true },
  { role: 'classifier', label: 'Sorts the work', model: 'nvidia/a', answered: true, sentence: '', needed: true },
  { role: 'recon', label: 'Looks around the code', model: 'nvidia/a', answered: true, sentence: '', needed: false },
]);

const choices = () => ([
  { id: 'nvidia/a', model: 'nvidia/a', name: 'a', provider: 'nvidia', tools: true, free: true, context_window: 128000 },
  { id: 'nvidia/lightning', model: 'nvidia/lightning', name: 'lightning', provider: 'nvidia', tools: true, free: true, context_window: 128000 },
]);
"""


def _node(body: str) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise start-models rendering"
    source = (
        PARTS.read_text(encoding="utf-8") + "\n" + SCRIPT.read_text(encoding="utf-8")
    )
    harness = (
        NODE_PRELUDE
        + "\n(async () => {\n"
        + body
        + "\n})().catch((error) => { console.error(error); process.exitCode = 1; });\n"
    )
    result = subprocess.run(
        [node, "-e", harness, source],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_models_source_uses_parts_text_and_only_act_for_requests() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "window.snodoStart.models" in source
    assert "model_access" in source
    assert "models" in source
    assert "parts." in source
    for forbidden in (
        "innerHTML",
        "insertAdjacentHTML",
        "outerHTML",
        "fetch(",
        "XMLHttpRequest",
        "document.write",
        "api_key",
        'type = "password"',
        'type="password"',
    ):
        assert forbidden not in source
    assert not re.search(r"https?://", source, re.IGNORECASE)
    assert not re.search(r"<input\b", source, re.IGNORECASE)


def test_first_screen_shows_free_models_another_provider_and_no_key_field() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
const root = start.models.model_access(data, null, act);
const full = text(root);
assert.ok(full.includes('Get snodo ready'));
assert.ok(full.includes("You don't need snodo cloud to use snodo."));
assert.ok(full.includes('It runs on this computer, with your own models.'));
assert.ok(full.includes('Free models'));
assert.ok(full.includes('With your own free key from NVIDIA or OpenRouter.'));
assert.ok(full.includes('Another provider'));
assert.ok(full.includes('OpenAI, Google, DeepSeek and others'));
assert.equal(buttonByText(root, 'NVIDIA').tagName, 'button');
assert.equal(buttonByText(root, 'OpenRouter').tagName, 'button');
assert.equal(buttonByText(root, 'Choose a provider').tagName, 'button');
assert.ok(full.includes('snodo cloud login'));
assert.ok(full.includes('snodo config pull'));
assert.equal(findAll(root, (item) => item.tagName === 'input').length, 0);
assert.equal(findAll(root, (item) => item.tagName === 'script').length, 0);
assert.equal(calls.length, 0);
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
const root = start.models.model_access(data, null, act);
buttonByText(root, 'NVIDIA').click();
assert.equal(calls.length, 0);
const chosen = text(root);
assert.ok(chosen.includes('Add your NVIDIA key'));
assert.ok(chosen.includes('NVIDIA offers these models for testing and evaluation'));
assert.ok(chosen.includes('Get a free key from NVIDIA'));
assert.ok(chosen.includes('Type this in a terminal'));
assert.ok(chosen.includes('It asks for the key there, so the key never passes through the browser.'));
const link = find(root, (item) => item.tagName === 'a');
assert.equal(link.href, 'https://build.nvidia.com');
assert.equal(link.attrs.href, 'https://build.nvidia.com');
assert.deepEqual(codeTexts(root), ['snodo config add nvidia']);
assert.equal(buttonByText(root, 'Copy').attrs['aria-label'], 'Copy the command');
assert.ok(chosen.includes('Waiting for the key.'));
assert.ok(chosen.includes('This page notices it by itself.'));
assert.equal(findAll(root, (item) => item.tagName === 'input').length, 0);

buttonByText(root, 'Check now').click();
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'nvidia' } },
]);

buttonByText(root, 'Choose something else').click();
assert.ok(text(root).includes('Get snodo ready'));
assert.equal(buttonByText(root, 'NVIDIA').tagName, 'button');
assert.equal(buttonByText(root, 'OpenRouter').tagName, 'button');
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const root = start.models.model_access(sampleData(), null, act);
buttonByText(root, 'Choose a provider').click();
let full = text(root);
assert.ok(full.includes('Add your OpenAI key'));
assert.ok(full.includes('The key stays on this computer.'));
assert.ok(full.includes('Have your API key ready'));
assert.deepEqual(codeTexts(root), ['snodo config add openai']);
const select = find(root, (item) => item.tagName === 'select');
assert.equal(select.value, 'openai');
assert.deepEqual(
  select.children.map((item) => item.value),
  ['anthropic', 'deepseek', 'google', 'openai'],
);
select.value = 'google';
select.listeners.change();
full = text(root);
assert.ok(full.includes('Add your Google key'));
assert.deepEqual(codeTexts(root), ['snodo config add google']);
assert.equal(calls.length, 0);
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
const root = start.models.model_access(data, null, act);
buttonByText(root, 'OpenRouter').click();
assert.ok(text(root).includes('Add your OpenRouter key'));
assert.ok(text(root).includes('OpenRouter limits its free models'));
assert.deepEqual(codeTexts(root), ['snodo config add openrouter']);
assert.equal(calls.length, 0);
""")


def test_waiting_lines_refused_key_and_tries_that_go_on() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
const first = start.models.model_access(data, null, act);
buttonByText(first, 'NVIDIA').click();

const runningWork = {
  name: 'use-key',
  running: true,
  lines: ["Trying the provider's models with the stored key.", 'nvidia/a: did not answer'],
  result: null,
  error: null,
};
const runningRoot = start.models.model_access(data, runningWork, act);
const runningText = text(runningRoot);
assert.ok(runningText.includes("Trying the provider's models with the stored key."));
assert.ok(runningText.includes('nvidia/a: did not answer'));
assert.equal(buttonByText(runningRoot, 'Check now').disabled, true);

const refusedWork = {
  name: 'use-key',
  running: false,
  lines: [],
  result: {
    ok: false,
    model: null,
    sentence: 'The provider refused the key; get another key at https://build.nvidia.com.',
    key_refused: true,
    tries: [{ model: 'nvidia/a', reason: 'the key was refused' }],
  },
  error: null,
};
const refusedRoot = start.models.model_access(data, refusedWork, act);
const refusedText = text(refusedRoot);
assert.ok(refusedText.includes('The provider refused the key; get another key at https://build.nvidia.com.'));
assert.ok(refusedText.includes('nvidia/a: the key was refused'));
const commands = codeTexts(refusedRoot).filter((item) => item === 'snodo config add nvidia');
assert.equal(commands.length, 2);
assert.ok(refusedText.includes('Waiting for the key.'));
assert.equal(buttonByText(refusedRoot, 'Check now').disabled, false);

const triesWork = {
  name: 'use-key',
  running: false,
  lines: [],
  result: {
    ok: false,
    model: null,
    sentence: 'No model answered.',
    key_refused: false,
    tries: [
      { model: 'nvidia/a', reason: 'timed out' },
      { model: 'nvidia/b', reason: 'the server could not be reached' },
    ],
  },
  error: null,
};
const triesRoot = start.models.model_access(data, triesWork, act);
const triesText = text(triesRoot);
assert.ok(triesText.includes('nvidia/a: timed out'));
assert.ok(triesText.includes('nvidia/b: the server could not be reached'));
buttonByText(triesRoot, 'Check now').click();
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'nvidia' } },
]);
""")


def test_models_all_roles_answered_and_manual_list_keeps_choice_open_list_and_focus() -> (
    None
):
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
const work = {
  name: 'check',
  running: false,
  lines: [],
  result: { ok: true, roles: answeredRoles(), choices: choices() },
  error: null,
};
const root = start.models.models(data, work, act);
const full = text(root);
assert.ok(full.includes('Your models are ready'));
assert.ok(full.includes('We asked each one a short question, and they answered.'));
for (const label of ['Writes the code', 'Checks the work', 'Sorts the work', 'Looks around the code']) {
  assert.ok(full.includes(label));
}
assert.equal(findAll(root, (item) => item.tagName === 'div' && (item.className || '').split(/\s+/).includes('start-row')).length, 4);
assert.equal(findAll(root, (item) => (item.className || '').split(/\s+/).includes('start-row-mark')).filter((item) => text(item) === '✓ answered').length, 4);
assert.ok(full.includes('One model for everything works. A second model for the checks finds more, and you can add one later.'));
assert.equal(buttonByText(root, 'Choose a project').tagName, 'button');
assert.equal(buttonByText(root, 'Use another model').tagName, 'button');
assert.equal(calls.length, 0);

buttonByText(root, 'Use another model').click();
assert.equal(calls.length, 0);
let panelText = text(root);
assert.ok(panelText.includes('Model that checks the work'));
assert.ok(panelText.includes('Your config changes only for this role.'));
const both = selects(root);
assert.equal(both.length, 2);
const roleSelect = both[0];
const modelSelect = both[1];
assert.equal(roleSelect.value, 'validator');
assert.deepEqual(modelSelect.children.map((item) => item.value), ['nvidia/lightning']);
modelSelect.value = 'nvidia/lightning';
modelSelect.listeners.change();
modelSelect.focus();

const redrawn = start.models.models(
  { ...data, models: { ...data.models, answered_before: true } },
  work,
  act,
);
panelText = text(redrawn);
assert.ok(panelText.includes('Model that checks the work'));
const redrawnSelects = selects(redrawn);
assert.equal(redrawnSelects.length, 2);
assert.equal(redrawnSelects[1].value, 'nvidia/lightning');
assert.equal(redrawnSelects[1].focused, true);
assert.equal(calls.length, 0);
""")


def test_models_one_role_without_answer_and_write_after_another_model_picked() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.models.roles[1].model = 'gone/old-model';
const work = {
  name: 'check',
  running: false,
  lines: [],
  result: {
    ok: false,
    roles: [
      { role: 'coder', label: 'Writes the code', model: 'nvidia/a', answered: true, sentence: 'It answered.', needed: true },
      { role: 'validator', label: 'Checks the work', model: 'gone/old-model', answered: false, reason: 'The server could not be reached.', sentence: 'The server could not be reached. Checks the work (gone/old-model) did not answer.', needed: true },
    ],
    choices: choices(),
  },
  error: null,
};
const root = start.models.models(data, work, act);
const full = text(root);
assert.ok(full.includes("One model didn't answer"));
assert.ok(full.includes('The server could not be reached.'));
assert.ok(full.includes('Pick another model for this role, and we ask it again.'));
assert.ok(full.includes('Writes the code'));
assert.ok(full.includes('✓ answered'));
assert.ok(full.includes('Checks the work'));
assert.ok(full.includes('✕ no answer'));
assert.ok(full.includes('Model that checks the work'));
assert.ok(full.includes('Your config changes only for this role.'));
assert.ok(full.includes('The server could not be reached. Pick another model for this role, and we ask it again.'));
assertNoBracketedRoleModel(root);
assert.equal(findAll(root, (item) => item.tagName === 'select').length, 1);
assert.equal(buttonByText(root, 'Use this model').tagName, 'button');
assert.equal(calls.length, 0);

const select = find(root, (item) => item.tagName === 'select');
assert.deepEqual(select.children.map((item) => item.value), ['nvidia/a', 'nvidia/lightning']);
select.value = 'nvidia/lightning';
select.listeners.change();
buttonByText(root, 'Use this model').click();
assert.deepEqual(calls, [
  {
    path: '/api/start/models/choose',
    body: { model: 'nvidia/lightning', roles: ['validator'] },
  },
]);
assert.equal(Object.prototype.hasOwnProperty.call(calls[0].body, 'key'), false);
assert.equal(Object.prototype.hasOwnProperty.call(calls[0].body, 'api_key'), false);
""")


def test_models_starts_the_check_by_itself_once_without_a_result() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
const root = start.models.models(data, null, act);
assert.deepEqual(calls, [{ path: '/api/start/models/check', body: {} }]);
assert.ok(text(root).includes('Checking your models.'));
assert.equal(findAll(root, (item) => item.tagName === 'input').length, 0);

const again = start.models.models(sampleData(), null, act);
assert.equal(calls.length, 1);
assert.ok(text(again).includes('Checking your models.'));

const running = start.models.models(sampleData(), {
  name: 'check',
  running: true,
  lines: ['Checking the configured models.'],
  result: null,
  error: null,
}, act);
assert.equal(calls.length, 1);
assert.ok(text(running).includes('Checking the configured models.'));
assert.equal(buttonByText(running, 'Check now'), undefined);
""")


def test_a_planted_script_is_shown_as_text_in_both_panels() -> None:
    _node(r"""
const planted = '<script>alert("x")</script>';
const act = () => {};
const data = {
  access: {
    free: [
      {
        name: 'nvidia',
        label: planted,
        key_url: planted,
        limits: planted,
      },
    ],
    other: [planted],
    stored: [],
  },
  models: {
    roles: [{ role: 'validator', label: planted, model: planted }],
    answered_before: false,
  },
};
const accessRoot = start.models.model_access(data, null, act);
buttonByText(accessRoot, planted).click();
const accessText = text(accessRoot);
assert.ok(accessText.includes(planted));
assert.equal(findAll(accessRoot, (item) => item.tagName === 'script').length, 0);

const work = {
  name: 'check',
  running: false,
  lines: [],
  result: {
    ok: false,
    roles: [
      {
        role: 'validator',
        label: planted,
        model: planted,
        answered: false,
        reason: planted,
        sentence: planted,
        needed: true,
      },
    ],
    choices: [{ id: planted, model: planted, name: planted, provider: planted }],
  },
  error: null,
};
const modelsRoot = start.models.models(data, work, act);
const modelsText = text(modelsRoot);
assert.ok(modelsText.includes(planted));
assert.equal(findAll(modelsRoot, (item) => item.tagName === 'script').length, 0);
assert.equal(findAll(accessRoot, (item) => item.tagName === 'script').length, 0);
""")


def test_redraw_keeps_chosen_provider_and_focus() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
const root = start.models.model_access(data, null, act);
buttonByText(root, 'NVIDIA').click();
const check = buttonByText(root, 'Check now');
check.focus();
const redrawn = start.models.model_access(
  { ...data, access: { ...data.access, stored: ['nvidia'] } },
  null,
  act,
);
assert.ok(text(redrawn).includes('Add your NVIDIA key'));
assert.deepEqual(codeTexts(redrawn), ['snodo config add nvidia']);
assert.equal(buttonByText(redrawn, 'Check now').focused, true);
assert.equal(calls.length, 0);
""")
    _node(r"""
const act = () => {};
const root = start.models.model_access(sampleData(), null, act);
buttonByText(root, 'Choose a provider').click();
const select = find(root, (item) => item.tagName === 'select');
select.value = 'google';
select.listeners.change();
select.focus();
const redrawn = start.models.model_access(sampleData(), null, act);
assert.ok(text(redrawn).includes('Add your Google key'));
assert.deepEqual(codeTexts(redrawn), ['snodo config add google']);
assert.equal(find(redrawn, (item) => item.tagName === 'select').focused, true);
""")

def test_models_uses_a_stored_key_by_itself_and_never_checks_instead() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = ['nvidia'];
data.models.chosen = false;
const root = start.models.models(data, null, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'nvidia' } },
]);
assert.ok(text(root).includes('Checking your models'));
assert.equal(buttonByText(root, 'Check now'), undefined);
assert.equal(findAll(root, (item) => item.tagName === 'input').length, 0);

// A second drawing makes no second automatic call, even with no new work.
const again = start.models.models(data, null, act);
assert.equal(calls.length, 1);
assert.ok(text(again).includes('Checking your models'));
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = ['openrouter', 'nvidia'];
data.models.chosen = false;
start.models.models(data, null, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'openrouter' } },
]);
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = ['nvidia', 'openrouter'];
data.models.chosen = false;
// The provider picked on the first screen wins when it has a key.
const accessRoot = start.models.model_access(data, null, act);
buttonByText(accessRoot, 'OpenRouter').click();
assert.equal(calls.length, 0);
start.models.models(data, null, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'openrouter' } },
]);
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = ['snodo-cloud', 'nvidia'];
data.models.chosen = false;
start.models.models(data, null, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'nvidia' } },
]);
""")


def test_models_uses_the_picked_provider_when_its_key_appears_even_if_chosen() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const beforeKey = sampleData();
beforeKey.access.stored = [];
beforeKey.models.chosen = true;
const accessRoot = start.models.model_access(beforeKey, null, act);
buttonByText(accessRoot, 'NVIDIA').click();
assert.equal(calls.length, 0);

const afterKey = sampleData();
afterKey.access.stored = ['openrouter', 'nvidia'];
afterKey.models.chosen = true;
const root = start.models.models(afterKey, null, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'nvidia' } },
]);
assert.ok(text(root).includes('Checking your models'));

const again = start.models.models(afterKey, null, act);
assert.equal(calls.length, 1);
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = ['nvidia'];
data.models.chosen = true;
// No provider was picked in this visit, so a chosen config is only checked.
start.models.models(data, null, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/check', body: {} },
]);
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
// Picked on the first screen while its key was already there is not an
// appearance after the pick; a chosen config is only checked.
const already = sampleData();
already.access.stored = ['nvidia'];
already.models.chosen = true;
const accessRoot = start.models.model_access(already, null, act);
buttonByText(accessRoot, 'NVIDIA').click();
start.models.models(already, null, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/check', body: {} },
]);
""")


def test_models_shows_running_use_key_lines_and_failure_with_retry_and_choose() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = ['nvidia'];
data.models.chosen = false;
const runningWork = {
  name: 'use-key',
  running: true,
  lines: ["Trying the provider's models with the stored key.", 'nvidia/a: did not answer'],
  result: null,
  error: null,
};
const runningRoot = start.models.models(data, runningWork, act);
const runningText = text(runningRoot);
assert.ok(runningText.includes('Checking your models'));
assert.ok(runningText.includes("Trying the provider's models with the stored key."));
assert.ok(runningText.includes('nvidia/a: did not answer'));
assert.equal(calls.length, 0);
assert.equal(find(runningRoot, (item) => item.tagName === 'input'), undefined);
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = ['nvidia'];
data.models.chosen = false;
const refusedWork = {
  name: 'use-key',
  running: false,
  lines: [],
  result: {
    ok: false,
    model: null,
    sentence: 'The provider refused the key; get another key at its website.',
    key_refused: true,
    tries: [{ model: 'nvidia/a', reason: 'the key was refused' }],
  },
  error: null,
};
const refusedRoot = start.models.models(data, refusedWork, act);
const refusedText = text(refusedRoot);
assert.ok(refusedText.includes('The provider refused the key; get another key at its website.'));
assert.ok(refusedText.includes('nvidia/a: the key was refused'));
assert.deepEqual(
  codeTexts(refusedRoot).filter((item) => item === 'snodo config add nvidia'),
  ['snodo config add nvidia'],
);
assert.equal(buttonByText(refusedRoot, 'Copy').attrs['aria-label'], 'Copy the command');
assert.equal(buttonByText(refusedRoot, 'Check now').tagName, 'button');
assert.equal(buttonByText(refusedRoot, 'Choose something else').tagName, 'button');
assert.equal(calls.length, 0);

buttonByText(refusedRoot, 'Check now').click();
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'nvidia' } },
]);
const redrawn = start.models.models(data, refusedWork, act);
assert.equal(calls.length, 1);
assert.ok(text(redrawn).includes('nvidia/a: the key was refused'));

const goSteps = [];
const rootWithGo = start.models.models(data, refusedWork, act, {
  go: (step) => { goSteps.push(step); },
});
buttonByText(rootWithGo, 'Choose something else').click();
assert.deepEqual(goSteps, ['model_access']);
const firstScreen = start.models.model_access(data, null, act);
assert.ok(text(firstScreen).includes('Get snodo ready'));
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = ['synthetic'];
data.models.chosen = false;
const triesWork = {
  name: 'use-key',
  running: false,
  lines: [],
  result: {
    ok: false,
    model: null,
    sentence: 'No model answered.',
    key_refused: false,
    tries: [
      { model: 'synthetic/a', reason: 'timed out' },
      { model: 'synthetic/b', reason: 'the server could not be reached' },
    ],
  },
  error: null,
};
const root = start.models.models(data, triesWork, act);
const full = text(root);
assert.ok(full.includes('No model answered.'));
assert.ok(full.includes('synthetic/a: timed out'));
assert.ok(full.includes('synthetic/b: the server could not be reached'));
assert.ok(codeTexts(root).includes('snodo config add synthetic'));
assert.equal(buttonByText(root, 'Copy').attrs['aria-label'], 'Copy the command');
buttonByText(root, 'Check now').click();
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'synthetic' } },
]);
""")


def test_models_saved_model_starts_the_check_once_and_shows_ready() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = ['nvidia'];
data.models.chosen = true;
const savedWork = {
  name: 'use-key',
  running: false,
  lines: ["Trying the provider's models with the stored key."],
  result: {
    ok: true,
    model: 'nvidia/a',
    sentence: 'nvidia/a answered and was saved for every role.',
    key_refused: false,
    tries: [{ model: 'nvidia/a', reason: '' }],
  },
  error: null,
};
const root = start.models.models(data, savedWork, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/check', body: {} },
]);
assert.ok(text(root).includes('Checking your models'));
assert.equal(buttonByText(root, 'Check now'), undefined);

const again = start.models.models(data, savedWork, act);
assert.equal(calls.length, 1);
assert.ok(text(again).includes('Checking your models'));

const checkedWork = {
  name: 'check',
  running: false,
  lines: [],
  result: { ok: true, roles: answeredRoles(), choices: choices() },
  error: null,
};
const ready = start.models.models(data, checkedWork, act);
assert.equal(calls.length, 1);
assert.ok(text(ready).includes('Your models are ready'));
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = ['nvidia'];
data.models.chosen = false;
// A model saved by an automatic call also gets exactly one automatic check.
const savedWork = {
  name: 'use-key',
  running: false,
  lines: [],
  result: {
    ok: true,
    model: 'nvidia/a',
    sentence: 'nvidia/a answered and was saved for every role.',
    key_refused: false,
    tries: [],
  },
  error: null,
};
start.models.models(data, savedWork, act);
start.models.models(data, savedWork, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/check', body: {} },
]);
""")


def test_models_other_cases_check_and_snodo_cloud_alone_checks() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = ['snodo-cloud'];
data.models.chosen = false;
const root = start.models.models(data, null, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/check', body: {} },
]);
assert.ok(text(root).includes('Checking your models'));
const again = start.models.models(data, null, act);
assert.equal(calls.length, 1);
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.access.stored = [];
data.models.chosen = false;
start.models.models(data, null, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/check', body: {} },
]);
""")



def test_check_now_on_the_first_screen_does_not_start_use_key_again() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
const accessRoot = start.models.model_access(data, null, act);
buttonByText(accessRoot, 'NVIDIA').click();
buttonByText(accessRoot, 'Check now').click();
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'nvidia' } },
]);

const afterKey = sampleData();
afterKey.access.stored = ['nvidia'];
const root = start.models.models(afterKey, null, act);
assert.equal(calls.filter((item) => item.path === '/api/start/models/use-key').length, 1);
assert.ok(text(root).includes('Checking your models'));

const again = start.models.models(afterKey, null, act);
assert.equal(calls.filter((item) => item.path === '/api/start/models/use-key').length, 1);
""")


def test_check_now_waiting_for_the_key_still_uses_it_once_it_appears() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => {
  calls.push({ path, body });
  return Promise.resolve({ waiting: true });
};
const data = sampleData();
const accessRoot = start.models.model_access(data, null, act);
buttonByText(accessRoot, 'NVIDIA').click();
buttonByText(accessRoot, 'Check now').click();
for (let round = 0; round < 4; round += 1) {
  await Promise.resolve();
}
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'nvidia' } },
]);

const afterKey = sampleData();
afterKey.access.stored = ['nvidia'];
const root = start.models.models(afterKey, null, act);
assert.deepEqual(calls, [
  { path: '/api/start/models/use-key', body: { provider: 'nvidia' } },
  { path: '/api/start/models/use-key', body: { provider: 'nvidia' } },
]);
assert.ok(text(root).includes('Checking your models'));

const again = start.models.models(afterKey, null, act);
assert.equal(calls.length, 2);
""")



def test_models_four_roles_with_one_model_get_one_choice_and_one_write() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
const work = {
  name: 'check',
  running: false,
  lines: [],
  result: {
    ok: false,
    roles: [
      {
        role: 'coder',
        label: 'Writes the code',
        model: 'nvidia/a',
        answered: false,
        reason: 'The key was refused.',
        sentence: 'The key was refused. Writes the code (nvidia/a) did not answer.',
        needed: true,
      },
      {
        role: 'validator',
        label: 'Checks the work',
        model: 'nvidia/a',
        answered: false,
        reason: 'The key was refused.',
        sentence: 'The key was refused. Checks the work (nvidia/a) did not answer.',
        needed: true,
      },
      {
        role: 'classifier',
        label: 'Sorts the work',
        model: 'nvidia/a',
        answered: false,
        reason: 'The key was refused.',
        sentence: 'The key was refused. Sorts the work (nvidia/a) did not answer.',
        needed: true,
      },
      {
        role: 'recon',
        label: 'Looks around the code',
        model: 'nvidia/a',
        answered: false,
        reason: 'The key was refused.',
        sentence: 'The key was refused. Looks around the code (nvidia/a) did not answer.',
        needed: false,
      },
    ],
    choices: choices(),
  },
  error: null,
};
const root = start.models.models(data, work, act);
const full = text(root);
assert.ok(full.includes("One model didn't answer"));
assert.ok(full.includes('The key was refused. Pick another model for these roles, and we ask it again.'));
assert.ok(full.includes('Model for everything'));
assert.ok(full.includes('Your config changes only for these roles.'));
assert.equal(findAll(root, (item) => (item.className || '').split(/\s+/).includes('start-pick')).length, 1);
assert.equal(selects(root).length, 1);
assert.equal(findAll(root, (item) => item.tagName === 'button' && text(item) === 'Use this model').length, 1);
assertNoBracketedRoleModel(root);
assert.equal(calls.length, 0);

buttonByText(root, 'Use this model').click();
assert.deepEqual(calls, [
  {
    path: '/api/start/models/choose',
    body: {
      model: 'nvidia/lightning',
      roles: ['coder', 'validator', 'classifier', 'recon'],
    },
  },
]);
assert.equal(Object.keys(calls[0].body).length, 2);
""")


def test_models_two_roles_with_different_models_get_two_choices_and_reasons() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.models.roles[0].model = 'gone/old-coder';
data.models.roles[1].model = 'gone/old-validator';
const work = {
  name: 'check',
  running: false,
  lines: [],
  result: {
    ok: false,
    roles: [
      {
        role: 'coder',
        label: 'Writes the code',
        model: 'gone/old-coder',
        answered: false,
        reason: 'The key was refused.',
        sentence: 'The key was refused. Writes the code (gone/old-coder) did not answer.',
        needed: true,
      },
      {
        role: 'validator',
        label: 'Checks the work',
        model: 'gone/old-validator',
        answered: false,
        reason: 'The server could not be reached.',
        sentence: 'The server could not be reached. Checks the work (gone/old-validator) did not answer.',
        needed: true,
      },
    ],
    choices: choices(),
  },
  error: null,
};
const root = start.models.models(data, work, act);
const full = text(root);
assert.ok(full.includes("Some models didn't answer"));
assert.ok(full.includes('The key was refused. Pick another model for this role, and we ask it again.'));
assert.ok(full.includes('The server could not be reached.'));
assert.equal(findAll(root, (item) => (item.className || '').split(/\s+/).includes('start-pick')).length, 2);
for (const pick of findAll(root, (item) => (item.className || '').split(/\s+/).includes('start-pick'))) {
  assert.equal(text(pick).includes('The server could not be reached.'), pick !== findAll(root, (item) => (item.className || '').split(/\s+/).includes('start-pick'))[0]);
}
const picks = findAll(root, (item) => (item.className || '').split(/\s+/).includes('start-pick'));
assert.ok(text(picks[0]).includes('Model that writes the code'));
assert.ok(text(picks[0]).includes('Your config changes only for this role.'));
assert.ok(text(picks[1]).includes('The server could not be reached.'));
assert.ok(text(picks[1]).includes('Model that checks the work'));
assert.ok(text(picks[1]).includes('Your config changes only for this role.'));
assert.equal(selects(root).length, 2);
const buttons = findAll(root, (item) => item.tagName === 'button' && text(item) === 'Use this model');
assert.equal(buttons.length, 2);
assertNoBracketedRoleModel(root);
assert.equal(calls.length, 0);

buttons[0].click();
assert.deepEqual(calls, [
  {
    path: '/api/start/models/choose',
    body: { model: 'nvidia/a', roles: ['coder'] },
  },
]);
""")


def test_models_failure_sentences_never_show_role_and_model_in_brackets() -> None:
    _node(r"""
const act = () => {};
const data = sampleData();
data.models.roles[0].model = 'gone/old-model';
data.models.roles[1].model = 'gone/old-model';
const work = {
  name: 'check',
  running: false,
  lines: [],
  result: {
    ok: false,
    roles: [
      {
        role: 'coder',
        label: 'Writes the code',
        model: 'gone/old-model',
        answered: false,
        reason: 'The server could not be reached.',
        sentence: 'The server could not be reached. Writes the code (gone/old-model) did not answer.',
        needed: true,
      },
      {
        role: 'validator',
        label: 'Checks the work',
        model: 'gone/old-model',
        answered: false,
        reason: 'The server could not be reached.',
        sentence: 'The server could not be reached. Checks the work (gone/old-model) did not answer.',
        needed: true,
      },
    ],
    choices: choices(),
  },
  error: null,
};
const root = start.models.models(data, work, act);
assertNoBracketedRoleModel(root);
const full = text(root);
assert.ok(full.includes('The server could not be reached. Pick another model for these roles, and we ask it again.'));
assert.ok(!full.includes('Writes the code (gone/old-model)'));
assert.ok(!full.includes('Checks the work (gone/old-model)'));
""")

def test_models_check_result_only_shows_for_the_configured_models() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
const work = {
  name: 'check',
  running: false,
  lines: [],
  result: { ok: true, roles: answeredRoles(), choices: choices() },
  error: null,
};
const root = start.models.models(data, work, act);
assert.ok(text(root).includes('Your models are ready'));
assert.equal(calls.length, 0);
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.models.roles[1].model = 'nvidia/other';
const work = {
  name: 'check',
  running: false,
  lines: [],
  result: { ok: true, roles: answeredRoles(), choices: choices() },
  error: null,
};
const root = start.models.models(data, work, act);
assert.deepEqual(calls, [{ path: '/api/start/models/check', body: {} }]);
let full = text(root);
assert.ok(full.includes('Checking your models'));
assert.ok(!full.includes('Your models are ready'));
assert.ok(!full.includes('✓ answered'));
assert.ok(!full.includes('nvidia/a'));

const again = start.models.models(data, work, act);
assert.equal(calls.length, 1);
full = text(again);
assert.ok(full.includes('Checking your models'));
assert.ok(!full.includes('Your models are ready'));
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
const work = {
  name: 'check',
  running: false,
  lines: [],
  result: {
    ok: true,
    roles: [
      { role: 'validator', label: 'Checks the work', model: 'nvidia/a', answered: true, sentence: '', needed: true },
    ],
    choices: choices(),
  },
  error: null,
};
const root = start.models.models(data, work, act);
const full = text(root);
assert.ok(full.includes('Your models are ready'));
assert.ok(full.includes('Checks the work'));
assert.ok(full.includes('✓ answered'));
assert.equal(calls.length, 0);
""")
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = sampleData();
data.models.roles = [];
const work = {
  name: 'check',
  running: false,
  lines: [],
  result: { ok: true, roles: answeredRoles(), choices: choices() },
  error: null,
};
const root = start.models.models(data, work, act);
assert.ok(text(root).includes('Your models are ready'));
assert.equal(calls.length, 0);
""")
