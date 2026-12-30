"""Node and static tests for the getting-started agent and watch panels."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).parents[2]
STATIC = ROOT / "snodo" / "web" / "static"
SCRIPT = STATIC / "start-agent.js"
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
    this.disabled = false;
    this.checked = false;
    this.focused = false;
    this.style = {};
    this.listeners = {};
    this.attrs = {};
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return this.attrs[name]; }
  focus() {
    this.focused = true;
    global.document.activeElement = this;
    if (this.listeners.focus) this.listeners.focus({ type: 'focus', target: this });
  }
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
const selection = {
  ranges: [],
  removed: 0,
  removeAllRanges() { this.removed += 1; this.ranges = []; },
  addRange(range) { this.ranges.push(range); },
};
let createdRange = null;

global.document = {
  activeElement: null,
  createElement: (tag) => new E(tag),
  createTextNode: (text) => textNode(text),
  createDocumentFragment: () => new E('#fragment'),
  createRange: () => {
    const range = {
      node: null,
      selectNodeContents(node) { this.node = node; },
      selectNode(node) { this.node = node; },
    };
    createdRange = range;
    return range;
  },
  getSelection: () => selection,
};
global.window = { getSelection: () => selection };
const setNavigator = (value) => Object.defineProperty(global, 'navigator', {
  value,
  configurable: true,
  writable: true,
});
setNavigator({});
const timers = [];
const clearedTimers = [];
global.setTimeout = (fn, ms) => {
  timers.push({ fn, ms });
  return timers.length;
};
global.clearTimeout = (id) => { clearedTimers.push(id); };

eval(process.argv[1]);
eval(process.argv[2]);

const parts = window.snodoStart.parts;
const agent = window.snodoStart.agent;
const all = (node) => [node, ...((node.children || []).flatMap(all))];
const text = (node) => node.textContent + (node.children || []).map(text).join('');
const find = (node, pred) => all(node).find(pred);
const findAll = (node, pred) => all(node).filter(pred);
const hasClass = (node, className) =>
  String(node.className || '').split(/\s+/).includes(className);
const nodeWithClass = (node, className) =>
  find(node, (item) => hasClass(item, className));
const nodesWithClass = (node, className) =>
  findAll(node, (item) => hasClass(item, className));
const buttonWithText = (node, label) =>
  find(node, (item) => item.tagName === 'button' && text(item) === label);
const step = (id, done) => ({
  id,
  title: id,
  done,
  fact: '',
  missing: [],
  commands: [],
});
const base = (overrides = {}) => ({
  steps: [step('model_access', true), step('your_agent', false), step('watch', false)],
  current: 'your_agent',
  access: { free: [], other: [], stored: [] },
  models: { roles: [], answered_before: false },
  starters: [],
  project: { path: '/home/person/demo', starter: 'mdtrail', checks: [] },
  rules: null,
  agents: [],
  texts: null,
  cloud: { on: false, declined: false },
  work: null,
  arrived: null,
  home: '/home/person',
  page_token: 'token',
  ...overrides,
});
"""


def _node(body: str) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise start-agent rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    prelude = PARTS.read_text(encoding="utf-8")
    harness = (
        NODE_PRELUDE
        + "\n(async () => {\n"
        + body
        + "\n})().catch((error) => { console.error(error); process.exitCode = 1; });\n"
    )
    result = subprocess.run(
        [node, "-e", harness, prelude, source],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_agent_panel_shows_each_kind_and_connects_only_ticked_names() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => {
  calls.push({ path, body });
  return { agents: [{ name: 'Claude Code', status: 'connected' }] };
};
const data = base({
  agents: [
    { name: 'Claude Code', state: 'new', start_command: 'claude' },
    { name: 'Cursor', state: 'new', start_command: null },
    { name: 'Windsurf', state: 'connected', start_command: null },
    { name: 'Codex', state: 'unreadable', start_command: 'codex' },
  ],
  texts: { first: 'FIRST TASK', second: null },
});
let panel = agent.yourAgent(data, null, act);

assert.ok(text(panel).includes('Connect the agent you use'));
assert.ok(text(panel).includes('Your own agent talks to you and hands the work to snodo. We found these on this computer.'));
assert.ok(text(panel).includes("snodo adds one entry to the agent's own config. Everything else in it stays the same."));

const rows = nodesWithClass(panel, 'start-agent-row');
assert.equal(rows.length, 4);
const claudeRow = rows.find((row) => text(row).includes('Claude Code'));
const cursorRow = rows.find((row) => text(row).includes('Cursor') && !text(row).includes('Claude'));
const windsurfRow = rows.find((row) => text(row).includes('Windsurf'));
const codexRow = rows.find((row) => text(row).includes('Codex'));

assert.ok(claudeRow);
const claudeBox = find(claudeRow, (item) => item.tagName === 'input');
assert.equal(claudeBox.type, 'checkbox');
assert.equal(claudeBox.checked, true);
assert.ok(text(claudeRow).includes('No entry for this project yet'));

const cursorBox = find(cursorRow, (item) => item.tagName === 'input');
assert.equal(cursorBox.checked, true);
assert.ok(text(windsurfRow).includes('Connected already'));
assert.equal(nodeWithClass(windsurfRow, 'start-agent-mark').textContent, '✓');
assert.ok(text(codexRow).includes('Its config could not be read, so it stays as it is'));
assert.equal(nodeWithClass(codexRow, 'start-agent-mark').textContent, '!');

let connectButton = buttonWithText(panel, 'Connect 2 agents');
assert.ok(connectButton);
assert.equal(connectButton.disabled, false);

cursorBox.checked = false;
cursorBox.listeners.change();
cursorBox.focus();
assert.equal(buttonWithText(panel, 'Connect Claude Code').disabled, false);

panel = agent.yourAgent(data, null, act);
const redrawnCursorBox = find(nodesWithClass(panel, 'start-agent-row').find((row) => text(row).includes('Cursor')), (item) => item.tagName === 'input');
assert.equal(redrawnCursorBox.checked, false);
assert.equal(redrawnCursorBox.focused, true);
const redrawnClaudeBox = find(nodesWithClass(panel, 'start-agent-row').find((row) => text(row).includes('Claude Code')), (item) => item.tagName === 'input');
assert.equal(redrawnClaudeBox.checked, true);

connectButton = buttonWithText(panel, 'Connect Claude Code');
assert.ok(connectButton);
connectButton.click();
assert.deepEqual(calls, [{
  path: '/api/start/agents/connect',
  body: { names: ['Claude Code'] },
}]);
assert.ok(text(panel).includes('Claude Code, Windsurf are connected. Start them again in the project folder:'));
assert.ok(text(panel).includes('cd ~/demo && claude'));
assert.ok(text(panel).includes('FIRST TASK'));
""")


def test_agent_panel_without_any_agent_names_snodo_install_and_goes_on() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const panel = agent.yourAgent(base({ agents: [], texts: null }), null, act);
assert.ok(text(panel).includes('No agent was found on this computer.'));
assert.ok(text(panel).includes('snodo install'));
assert.equal(find(panel, (item) => item.tagName === 'input'), undefined);
assert.ok(!text(panel).includes('Connect Claude Code'));

const skip = buttonWithText(panel, "I'll do it myself");
assert.ok(skip);
skip.click();
assert.equal(calls.length, 0);
assert.ok(text(panel).includes('Now ask your agent'));
""")


def test_agent_panel_texts_for_a_starter_and_for_an_own_project() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const moves = [];
const starter = base({
  steps: [step('your_agent', true), step('watch', false)],
  agents: [{ name: 'Claude Code', state: 'connected', start_command: 'claude' }],
  texts: { first: 'FIRST TASK WORDS', second: 'SECOND TASK WORDS' },
});
const panel = agent.yourAgent(starter, null, act, { go: (key) => moves.push(key) });
assert.ok(text(panel).includes('Now ask your agent'));
assert.ok(text(panel).includes('Claude Code is connected. Start it again in the project folder:'));
assert.ok(text(panel).includes('cd ~/demo && claude'));

const commandBox = nodeWithClass(panel, 'start-command');
assert.ok(commandBox);
const commandCopy = find(commandBox, (item) => item.tagName === 'button');
assert.equal(text(commandCopy), 'Copy');
assert.equal(commandCopy.attrs['aria-label'], 'Copy the command');

const cards = nodesWithClass(panel, 'start-text-card');
assert.equal(cards.length, 2);
assert.ok(text(cards[0]).includes('Say this to it'));
assert.ok(text(cards[0]).includes('Change the words if you want something else.'));
assert.ok(text(cards[0]).includes('FIRST TASK WORDS'));
assert.ok(text(cards[1]).includes('Then try this one'));
assert.ok(text(cards[1]).includes('a check should say no'));
assert.ok(text(cards[1]).includes('SECOND TASK WORDS'));
const copyTextButtons = findAll(panel, (item) => item.tagName === 'button' && text(item) === 'Copy the text');
assert.equal(copyTextButtons.length, 2);

const writes = [];
setNavigator({ clipboard: { writeText: async (value) => { writes.push(value); } } });
copyTextButtons[0].click();
await Promise.resolve();
await Promise.resolve();
assert.deepEqual(writes, ['FIRST TASK WORDS']);
assert.equal(copyTextButtons[0].textContent, 'Copied');
assert.ok(timers.length >= 1);
timers[timers.length - 1].fn();
assert.equal(copyTextButtons[0].textContent, 'Copy the text');

const watch = buttonWithText(panel, 'Watch it work');
assert.ok(watch);
watch.click();
assert.deepEqual(moves, ['watch']);

const own = base({
  project: { path: '/home/person/own', starter: null, checks: [] },
  steps: [step('your_agent', true), step('watch', false)],
  agents: [{ name: 'Cursor', state: 'connected', start_command: null }],
  texts: { first: 'Read the snodo guide. Do <what you want>', second: null },
});
const ownPanel = agent.yourAgent(own, null, act);
const ownCards = nodesWithClass(ownPanel, 'start-text-card');
assert.equal(ownCards.length, 1);
assert.ok(text(ownCards[0]).includes('<what you want>'));
assert.ok(!text(ownPanel).includes('Then try this one'));
assert.ok(text(ownPanel).includes('cd ~/own'));
""")


def test_watch_panel_waits_links_and_cloud_card_declines_and_shows_on() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => {
  calls.push({ path, body });
  return { ok: true, declined: true };
};
const data = base({
  steps: [step('your_agent', true), step('watch', false)],
  agents: [{ name: 'Claude Code', state: 'connected', start_command: 'claude' }],
  cloud: { on: false, declined: false },
});
const panel = agent.watchItWork(data, null, act);
assert.ok(text(panel).includes('Watch it work'));
assert.ok(text(panel).includes('Everything is ready. As soon as your agent sends a task, it shows up here.'));
const status = find(panel, (item) => item.attrs.role === 'status');
assert.ok(status);
assert.ok(text(status).includes('Waiting for the first task'));
assert.ok(text(status).includes('Nothing has arrived from Claude Code yet.'));

const links = nodesWithClass(panel, 'start-link-card');
assert.equal(links.length, 2);
assert.equal(links[0].attrs.href, '#/now');
assert.ok(text(links[0]).includes('Now'));
assert.ok(text(links[0]).includes('The work, as it happens'));
assert.equal(links[1].attrs.href, '#/protocol');
assert.ok(text(links[1]).includes('House rules'));
assert.ok(text(links[1]).includes('Each check, and what it does to a task'));

const cloud = nodeWithClass(panel, 'start-cloud');
assert.ok(cloud);
assert.ok(text(cloud).includes('Follow your runs from anywhere'));
assert.ok(text(cloud).includes('optional'));
assert.ok(text(cloud).includes('snodo cloud'));
assert.ok(text(cloud).includes('When connected, records of your tasks and checks are sent. Your code stays here, except where an answer quotes it.'));
assert.ok(buttonWithText(cloud, 'Connect this computer'));
const noThanks = buttonWithText(cloud, 'No, thanks');
assert.ok(noThanks);

noThanks.click();
assert.deepEqual(calls, [{ path: '/api/start/cloud/decline', body: {} }]);
assert.ok(!text(panel).includes('Follow your runs from anywhere'));
assert.equal(nodeWithClass(panel, 'start-cloud'), undefined);

const again = agent.watchItWork(data, null, act);
assert.ok(!text(again).includes('Follow your runs from anywhere'));

const onData = base({
  cloud: { on: true, declined: false },
});
const onPanel = agent.watchItWork(onData, null, act);
assert.ok(text(onPanel).includes('snodo cloud is on'));
assert.ok(text(onPanel).includes('new runs appear'));
assert.ok(!text(onPanel).includes('No, thanks'));
assert.equal(find(onPanel, (item) => item.tagName === 'button' && text(item) === 'Connect this computer'), undefined);

const freshData = base({
  project: { path: '/home/person/another', starter: 'mdtrail', checks: [] },
  cloud: { on: false, declined: false },
});
const freshPanel = agent.watchItWork(freshData, null, act);
const connect = buttonWithText(freshPanel, 'Connect this computer');
assert.ok(connect);
connect.click();
assert.equal(calls[calls.length - 1].path, '/api/start/cloud/connect');
assert.deepEqual(calls[calls.length - 1].body, {});
""")


def test_watch_panel_arrived_task_text_four_stages_and_failed_mark() -> None:
    _node(r"""
const calls = [];
const act = (path, body) => { calls.push({ path, body }); };
const moves = [];
const data = base({
  cloud: { on: true, declined: false },
  arrived: {
    text: 'Number headings the way GitHub does. Add tests.',
    stages: [
      { name: 'Checks before coding', state: 'done', note: 'clear, safe, fits the project' },
      { name: 'Writing the code', state: 'now', note: 'editing mdtrail.py' },
      { name: 'Tests and acceptance', state: 'later', note: '' },
      { name: 'Merging into main', state: 'failed', note: 'stopped by tests' },
    ],
  },
});
const panel = agent.watchItWork(data, null, act, { go: (key) => moves.push(key) });
assert.ok(text(panel).includes('Your first task is running'));
assert.ok(text(panel).includes('Number headings the way GitHub does. Add tests.'));
const stages = nodesWithClass(panel, 'start-stage');
assert.equal(stages.length, 4);

assert.ok(hasClass(stages[0], 'start-stage-done'));
assert.equal(nodeWithClass(stages[0], 'start-stage-mark').textContent, '✓');
assert.equal(nodeWithClass(stages[0], 'start-stage-mark').attrs['aria-label'], 'Done');
assert.ok(text(stages[0]).includes('clear, safe, fits the project'));

assert.ok(hasClass(stages[1], 'start-stage-now'));
assert.equal(nodeWithClass(stages[1], 'start-stage-mark').textContent, '›');
assert.equal(nodeWithClass(stages[1], 'start-stage-mark').attrs['aria-label'], 'Now');
assert.ok(text(stages[1]).includes('editing mdtrail.py'));

assert.ok(hasClass(stages[2], 'start-stage-later'));
assert.equal(nodeWithClass(stages[2], 'start-stage-mark').textContent, '·');
assert.equal(nodeWithClass(stages[2], 'start-stage-mark').attrs['aria-label'], 'Later');

assert.ok(hasClass(stages[3], 'start-stage-failed'));
const failedMark = nodeWithClass(stages[3], 'start-stage-mark');
assert.notEqual(failedMark.textContent, '✓');
assert.equal(failedMark.textContent, '✕');
assert.equal(failedMark.attrs['aria-label'], 'Failed');
assert.ok(text(stages[3]).includes('Failed'));
assert.ok(text(stages[3]).includes('stopped by tests'));

const open = buttonWithText(panel, 'Open it in the dashboard');
assert.ok(open);
open.click();
assert.deepEqual(moves, ['now']);
assert.ok(!text(panel).includes('Waiting for the first task'));
""")


def test_planted_script_is_shown_as_text_and_source_is_plain() -> None:
    _node(r"""
const planted = '<script>alert("x")</script>';
const data = base({
  steps: [step('your_agent', true), step('watch', false)],
  agents: [{ name: planted, state: 'connected', start_command: 'claude' }],
  texts: { first: planted, second: planted + ' second' },
});
const panel = agent.yourAgent(data, null, () => {});
assert.ok(text(panel).includes(planted));
assert.equal(find(panel, (item) => item.tagName === 'script'), undefined);

const watchData = base({
  cloud: { on: true },
  arrived: {
    text: planted,
    stages: [
      { name: planted, state: 'failed', note: planted },
      { name: 'Writing the code', state: 'now', note: planted },
      { name: 'Tests and acceptance', state: 'later', note: '' },
      { name: 'Merging into main', state: 'later', note: '' },
    ],
  },
});
const watchPanel = agent.watchItWork(watchData, null, () => {});
assert.ok(text(watchPanel).includes(planted));
assert.equal(find(watchPanel, (item) => item.tagName === 'script'), undefined);
assert.ok(!('innerHTML' in panel));

const cloudData = base({ cloud: { on: false, declined: false } });
const cloudPanel = agent.watchItWork(cloudData, null, () => {});
const cloudText = nodeWithClass(cloudPanel, 'start-cloud-text');
assert.equal(find(cloudText, (item) => item.tagName === 'script'), undefined);
assert.ok(text(cloudText).includes('snodo cloud'));
""")

    source = SCRIPT.read_text(encoding="utf-8")
    assert "window.snodoStart.agent" in source
    assert "yourAgent" in source
    assert "watchItWork" in source
    for expected in (
        "/api/start/agents/connect",
        "/api/start/cloud/connect",
        "/api/start/cloud/decline",
    ):
        assert expected in source
    for forbidden in (
        "innerHTML",
        "insertAdjacentHTML",
        "outerHTML",
        "fetch(",
        "XMLHttpRequest",
        "document.write",
    ):
        assert forbidden not in source
    assert not re.search(r"https?://(?!app\.snodo\.dev)", source, re.IGNORECASE)
