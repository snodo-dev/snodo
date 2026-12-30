"""Node and static tests for the getting-started project panels."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).parents[2]
STATIC = ROOT / "snodo" / "web" / "static"
SCRIPT = STATIC / "start-project.js"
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
    this.checked = false;
    this.selected = false;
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
const codeTexts = (root) =>
  findAll(root, (item) => item.tagName === 'code').map((item) => text(item));
const inputs = (root) => findAll(root, (item) => item.tagName === 'input');

const starterRows = () => ([
  {
    id: 'mdtrail',
    summary: 'Finds dead links in your docs, without a network.',
    folder: '~/mdtrail',
  },
  {
    id: 'dotgap',
    summary: 'Finds what is missing in your .env file, and never prints a value.',
    folder: '~/dotgap',
  },
]);

const passingChecks = () => ([
  { sentence: 'Git is installed', ok: true, commands: [] },
  { sentence: 'Git knows your name and email', ok: true, commands: [] },
  { sentence: 'We make the first commit for you', ok: true, commands: [] },
]);

const projectData = (overrides = {}) => Object.assign({
  starters: starterRows(),
  project: {
    path: '~/mdtrail',
    starter: 'mdtrail',
    checks: passingChecks(),
  },
}, overrides);

const missingCommit = () => ([
  { sentence: 'Git is installed', ok: true, commands: [] },
  { sentence: 'Git knows your name and email', ok: true, commands: [] },
  {
    sentence: 'This folder has no commit yet',
    ok: false,
    commands: ['git add .', 'git commit -m "First commit"'],
  },
]);

const rulesData = (overrides = {}) => Object.assign({
  starters: starterRows(),
  project: { path: '~/mdtrail', starter: 'mdtrail', checks: passingChecks() },
  rules: {
    test_command: 'python3 -m unittest',
    test_command_editable: false,
    trust_warning: 'snodo runs AI agents that execute code in it, including its test and build commands.',
    set_up: false,
  },
}, overrides);
"""


def _node(body: str) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise start-project rendering"
    source = PARTS.read_text(encoding="utf-8") + "\n" + SCRIPT.read_text(encoding="utf-8")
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


def test_project_source_is_plain_and_uses_only_act_for_requests() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "window.snodoStart.project" in source
    assert "window.snodoStart.parts" in source
    assert "createElement" in source
    assert "textContent" in source
    for forbidden in (
        "innerHTML",
        "insertAdjacentHTML",
        "outerHTML",
        "fetch(",
        "XMLHttpRequest",
        "document.write",
    ):
        assert forbidden not in source
    assert not re.search(r"https?://", source, re.IGNORECASE)
    assert "/api/start/project/check" in source
    assert "/api/start/project/choose" in source
    assert "/api/start/rules/set-up" in source


def test_project_shows_three_choices_and_keeps_typed_folder_and_focus() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const data = projectData();
const first = start.project.project(data, act);
const full = text(first);
assert.ok(full.includes('Pick a project'));
assert.ok(full.includes('Two small open source tools to start with, yours to keep and improve. Or bring your own code.'));
const choices = findAll(first, (item) => item.tagName === 'button' && item.className.includes('start-choice'));
assert.equal(choices.length, 3);
assert.deepEqual(
  choices.map((item) => find(item, (child) => child.className.includes('start-choice-title')).textContent),
  ['mdtrail', 'dotgap', 'A project of mine'],
);
assert.equal(choices[0].attrs['aria-pressed'], 'true');
assert.equal(choices[1].attrs['aria-pressed'], 'false');
assert.equal(choices[2].attrs['aria-pressed'], 'false');
assert.ok(full.includes('Finds dead links in your docs, without a network.'));
assert.ok(full.includes('Any git repository on this computer. You describe the task.'));

const folder = find(first, (item) => item.tagName === 'input' && item.type === 'text');
assert.ok(folder);
assert.equal(folder.value, '~/mdtrail');
assert.ok(text(first).includes('Git is installed'));
assert.equal(buttonByText(first, 'Create mdtrail').disabled, false);
assert.equal(calls.length, 0);

choices[2].click();
assert.equal(text(first).includes('A project of mine'), true);
const ownFolder = find(first, (item) => item.tagName === 'input' && item.type === 'text');
assert.notEqual(ownFolder, folder);
ownFolder.focus();
ownFolder.value = '~/code/my-app';
ownFolder.listeners.change();

const redrawn = start.project.project(projectData(), act);
const redrawnFolder = find(redrawn, (item) => item.tagName === 'input' && item.type === 'text');
assert.equal(redrawnFolder.value, '~/code/my-app');
assert.equal(redrawnFolder.focused, true);
const redrawnChoices = findAll(redrawn, (item) => item.tagName === 'button' && item.className.includes('start-choice'));
assert.equal(redrawnChoices[2].attrs['aria-pressed'], 'true');
assert.equal(redrawnChoices[0].attrs['aria-pressed'], 'false');
assert.equal(buttonByText(redrawn, 'Use this project').disabled, false);
assert.equal(calls.length, 0);
""")


def test_missing_check_shows_commands_then_nothing_missing_shows_button() -> None:
    _node(r"""
const calls = [];
let nextChecks = passingChecks();
const act = (path, body) => {
  calls.push({ path, body });
  if (path === '/api/start/project/check') return { checks: nextChecks };
  return {};
};
const data = projectData({
  project: { path: '~/code/my-app', starter: null, checks: missingCommit() },
});
const root = start.project.project(data, act);
const full = text(root);
assert.ok(full.includes('This folder has no commit yet'));
assert.deepEqual(codeTexts(root), ['git add .', 'git commit -m "First commit"']);
const again = buttonByText(root, 'Check again');
assert.ok(again);
assert.equal(buttonByText(root, 'Use this project'), undefined);
assert.equal(buttonByText(root, 'Create mdtrail'), undefined);

again.click();
assert.deepEqual(calls, [
  { path: '/api/start/project/check', body: { folder: '~/code/my-app' } },
]);
let after = text(root);
assert.ok(!after.includes('This folder has no commit yet'));
assert.equal(buttonByText(root, 'Check again'), undefined);
assert.ok(buttonByText(root, 'Use this project'));
assert.equal(buttonByText(root, 'Use this project').disabled, false);

const chooseCalls = [];
const chooseAct = (path, body) => {
  chooseCalls.push({ path, body });
  return { project: { path: '~/code/my-app', starter: null, checks: passingChecks() } };
};
const chooseRoot = start.project.project(data, chooseAct);
const chooseMissing = buttonByText(chooseRoot, 'Check again');
assert.ok(chooseMissing);
// The stale redraw still has the missing check until it is checked again.
assert.equal(buttonByText(chooseRoot, 'Use this project'), undefined);
""")


def test_refused_folder_shows_its_error_sentence() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => {
  calls.push({ path, body });
  if (path === '/api/start/project/choose') {
    return { error: 'Cannot use a hidden folder for a Snodo project.' };
  }
  return {};
};
const data = projectData({
  project: { path: '~/code/my-app', starter: null, checks: passingChecks() },
});
const root = start.project.project(data, act);
buttonByText(root, 'Use this project').click();
assert.deepEqual(calls, [
  { path: '/api/start/project/choose', body: { folder: '~/code/my-app', starter: null } },
]);
const error = find(root, (item) => item.className === 'start-error');
assert.ok(error);
assert.equal(error.textContent, 'Cannot use a hidden folder for a Snodo project.');
assert.equal(error.attrs.role, 'alert');

const asyncCalls = [];
const asyncAct = (path, body) => {
  asyncCalls.push({ path, body });
  return Promise.resolve('The folder is not a git repository.');
};
const checked = start.project.project(projectData({
  project: { path: '~/code/my-app', starter: null, checks: missingCommit() },
}), asyncAct);
buttonByText(checked, 'Check again').click();
await Promise.resolve();
await Promise.resolve();
assert.equal(find(checked, (item) => item.className === 'start-error').textContent, 'The folder is not a git repository.');
""")


def test_house_rules_trust_box_is_empty_until_ticked_and_writes_true() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => {
  calls.push({ path, body });
  return { sentence: 'House rules are in place at ~/code/my-app/.snodo/protocol.yml.', set_up: true };
};
const data = rulesData();
const root = start.project.house_rules(data, act);
const full = text(root);
assert.ok(full.includes('These are the house rules'));
assert.ok(full.includes('They live in one file in the project, so you can change them whenever you like.'));
assert.ok(full.includes('Before any code'));
assert.ok(full.includes('Is the task clear, safe, and in line with how the project is built?'));
assert.ok(full.includes('After the code'));
assert.ok(full.includes('Do the tests pass, and does it do what the task asked?'));
assert.deepEqual(codeTexts(root), ['python3 -m unittest', 'main']);
for (const sentence of [
  'Is the task clear, safe, and in line with how the project is built?',
  'Do the tests pass, and does it do what the task asked?',
  'The work is merged into main on this computer. Nothing is pushed.',
]) {
  const node = find(root, (item) => text(item) === sentence && item.tagName !== 'code');
  assert.ok(node, sentence);
  assert.ok(!node.className.split(/\s+/).includes('start-row-value'), sentence);
}
const afterValue = find(root, (item) =>
  item.className.split(/\s+/).includes('start-row-text') &&
  text(item).includes('Do the tests pass'));
assert.ok(afterValue);
const afterSentence = afterValue.children.findIndex((item) =>
  item.tagName === 'span' && text(item) === 'Do the tests pass, and does it do what the task asked?');
const afterCommand = afterValue.children.findIndex((item) =>
  item.tagName === 'code' && text(item) === 'python3 -m unittest');
assert.ok(afterSentence >= 0);
assert.ok(afterCommand > afterSentence);
assert.ok(afterValue.children[afterCommand].className.split(/\s+/).includes('start-rule-command'));
assert.ok(full.includes('When all agree'));
assert.ok(full.includes('The work is merged into main on this computer. Nothing is pushed.'));
assert.ok(full.includes('I trust this project.'));
assert.ok(full.includes('snodo runs AI agents that execute code in it, including its test and build commands.'));

const checkbox = find(root, (item) => item.tagName === 'input' && item.type === 'checkbox');
assert.ok(checkbox);
assert.equal(checkbox.checked, false);
const setButton = buttonByText(root, 'Set up the project');
assert.equal(setButton.disabled, true);
setButton.click();
assert.deepEqual(calls, []);

checkbox.checked = true;
checkbox.listeners.change();
assert.equal(setButton.disabled, false);
setButton.click();
assert.deepEqual(calls, [
  { path: '/api/start/rules/set-up', body: { trusted: true, test_command: null } },
]);
let redrawn = start.project.house_rules(data, act);
let redrawnBox = find(redrawn, (item) => item.tagName === 'input' && item.type === 'checkbox');
assert.equal(redrawnBox.checked, false);
assert.equal(buttonByText(redrawn, 'Set up the project').disabled, true);

const errorAct = (path, body) => {
  calls.push({ path, body });
  return { error: 'No project is chosen yet.' };
};
const errorRoot = start.project.house_rules(data, errorAct);
const errorBox = find(errorRoot, (item) => item.tagName === 'input' && item.type === 'checkbox');
const errorButton = buttonByText(errorRoot, 'Set up the project');
errorBox.checked = true;
errorBox.listeners.change();
assert.equal(errorButton.disabled, false);
errorButton.click();
assert.equal(find(errorRoot, (item) => item.className === 'start-error').textContent, 'No project is chosen yet.');
const afterErrorBox = find(errorRoot, (item) => item.tagName === 'input' && item.type === 'checkbox');
assert.equal(afterErrorBox.checked, false);
assert.equal(buttonByText(errorRoot, 'Set up the project').disabled, true);
assert.equal(errorRoot.attrs['role'], undefined);
""")


def test_typed_test_command_survives_redraw_and_is_sent() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => {
  calls.push({ path, body });
  return { sentence: 'House rules are in place.', set_up: true };
};
const data = rulesData({
  project: { path: '~/code/my-app', starter: null, checks: passingChecks() },
  rules: {
    test_command: null,
    test_command_editable: true,
    trust_warning: 'Only continue if this repository is yours or you trust its contents.',
    set_up: false,
  },
});
const root = start.project.house_rules(data, act);
let full = text(root);
assert.ok(full.includes('No tests will run until you set a test command.'));
const input = find(root, (item) => item.tagName === 'input' && item.type === 'text');
assert.ok(input);
assert.equal(input.value, '');
input.focus();
input.value = 'pytest -q';
input.listeners.input();
assert.ok(!text(root).includes('No tests will run until you set a test command.'));

const redrawn = start.project.house_rules(rulesData({
  project: { path: '~/code/my-app', starter: null, checks: passingChecks() },
  rules: {
    test_command: null,
    test_command_editable: true,
    trust_warning: 'Only continue if this repository is yours or you trust its contents.',
    set_up: false,
  },
}), act);
const redrawnInput = find(redrawn, (item) => item.tagName === 'input' && item.type === 'text');
assert.equal(redrawnInput.value, 'pytest -q');
assert.equal(redrawnInput.focused, true);

const checkbox = find(redrawn, (item) => item.tagName === 'input' && item.type === 'checkbox');
checkbox.checked = true;
checkbox.listeners.change();
buttonByText(redrawn, 'Set up the project').click();
assert.deepEqual(calls, [
  { path: '/api/start/rules/set-up', body: { trusted: true, test_command: 'pytest -q' } },
]);

""")


def test_empty_test_command_is_sent_as_none() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => {
  calls.push({ path, body });
  return { sentence: 'House rules are in place.', set_up: true };
};
const data = rulesData({
  project: { path: '~/code/my-app', starter: null, checks: passingChecks() },
  rules: {
    test_command: null,
    test_command_editable: true,
    trust_warning: 'Only continue if this repository is yours or you trust its contents.',
    set_up: false,
  },
});
const root = start.project.house_rules(data, act);
const input = find(root, (item) => item.tagName === 'input' && item.type === 'text');
assert.equal(input.value, '');
const box = find(root, (item) => item.tagName === 'input' && item.type === 'checkbox');
box.checked = true;
box.listeners.change();
buttonByText(root, 'Set up the project').click();
assert.deepEqual(calls, [
  { path: '/api/start/rules/set-up', body: { trusted: true, test_command: null } },
]);
""")


def test_planted_script_is_shown_as_text_everywhere() -> None:
    _node(r"""
const planted = '<script>alert(1)</script>';
const data = {
  starters: [{ id: 'mdtrail', summary: planted, folder: '~/mdtrail' }],
  project: {
    path: '~/code/my-app',
    starter: null,
    checks: [
      { sentence: planted, ok: false, commands: [planted] },
    ],
  },
  rules: {
    test_command: planted,
    test_command_editable: false,
    trust_warning: planted,
    set_up: false,
  },
};
const root = start.project.project(data, () => ({ error: planted }));
assert.equal(findAll(root, (item) => item.tagName === 'script').length, 0);
assert.ok(text(root).includes(planted));
assert.deepEqual(codeTexts(root), [planted]);
buttonByText(root, 'Check again').click();
assert.equal(findAll(root, (item) => item.tagName === 'script').length, 0);
assert.equal(find(root, (item) => item.className === 'start-error').textContent, planted);
assert.ok(text(root).includes(planted));

const rulesRoot = start.project.house_rules(data, () => ({}));
assert.equal(findAll(rulesRoot, (item) => item.tagName === 'script').length, 0);
assert.ok(text(rulesRoot).includes(planted));
assert.ok(codeTexts(rulesRoot).includes(planted));
""")
