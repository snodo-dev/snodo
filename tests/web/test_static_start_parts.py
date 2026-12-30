"""Node and static tests for the shared getting-started page parts."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path


ROOT = Path(__file__).parents[2]
STATIC = ROOT / "snodo" / "web" / "static"
SCRIPT = STATIC / "start-parts.js"
STYLESHEET = STATIC / "start.css"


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
const selection = {
  ranges: [],
  removed: 0,
  removeAllRanges() { this.removed += 1; this.ranges = []; },
  addRange(range) { this.ranges.push(range); },
};
let createdRange = null;

global.document = {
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

const parts = window.snodoStart.parts;
const all = (node) => [node, ...((node.children || []).flatMap(all))];
const text = (node) => node.textContent + (node.children || []).map(text).join('');
const find = (node, pred) => all(node).find(pred);
const findAll = (node, pred) => all(node).filter(pred);
const nodeWithClass = (node, className) =>
  find(node, (item) => item.className.split(/\s+/).includes(className));
"""


def _node(body: str) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise start-parts rendering"
    source = SCRIPT.read_text(encoding="utf-8")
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


def test_parts_build_blocks_and_keep_text_as_text() -> None:
    _node(r"""
const p = parts.el('p', '<script>alert("x")</script>', 'start-demo');
assert.equal(p.tagName, 'p');
assert.equal(p.textContent, '<script>alert("x")</script>');
assert.equal(p.className, 'start-demo');
assert.equal(p.children.length, 0);
assert.ok(!('innerHTML' in p));

const heading = parts.heading('Get snodo ready', 'An agent writes the code.');
assert.equal(heading.className, 'start-heading');
assert.equal(find(heading, (item) => item.tagName === 'h2').textContent, 'Get snodo ready');
assert.equal(nodeWithClass(heading, 'start-sentence').textContent, 'An agent writes the code.');
const plantedHeading = parts.heading('<script>x</script>', '<b>sentence</b>');
assert.equal(find(plantedHeading, (item) => item.tagName === 'h2').textContent, '<script>x</script>');
assert.equal(nodeWithClass(plantedHeading, 'start-sentence').textContent, '<b>sentence</b>');

const clicked = [];
const primary = parts.primaryButton('Choose a project', () => clicked.push('primary'));
const outlined = parts.outlinedButton("I'll do it myself", () => clicked.push('outlined'));
const plain = parts.plainButton('No, thanks', () => clicked.push('plain'));
for (const button of [primary, outlined, plain]) {
  assert.equal(button.tagName, 'button');
  assert.equal(button.type, 'button');
  assert.ok(button.className.includes('start-button'));
  assert.equal(button.disabled, false);
}
assert.ok(primary.className.includes('start-button-primary'));
assert.ok(outlined.className.includes('start-button-outlined'));
assert.ok(plain.className.includes('start-button-plain'));
primary.click();
outlined.click();
plain.click();
assert.deepEqual(clicked, ['primary', 'outlined', 'plain']);
const disabled = parts.primaryButton('Set up the project', () => clicked.push('disabled'), { disabled: true });
assert.equal(disabled.disabled, true);
disabled.click();
assert.deepEqual(clicked, ['primary', 'outlined', 'plain']);
const generic = parts.button('Retry', 'outlined', () => clicked.push('retry'));
generic.click();
assert.deepEqual(clicked, ['primary', 'outlined', 'plain', 'retry']);

const fine = parts.line('fine', 'Git is installed');
const attention = parts.line('attention', '<script>tag</script>');
const none = parts.line('no answer', 'The server could not be reached.');
assert.equal(fine.className, 'start-line');
assert.equal(attention.className, 'start-line');
assert.equal(none.className, 'start-line');
assert.equal(nodeWithClass(fine, 'start-mark').textContent, '✓');
assert.equal(nodeWithClass(attention, 'start-mark').textContent, '!');
assert.equal(nodeWithClass(none, 'start-mark').textContent, '✕');
assert.equal(nodeWithClass(fine, 'start-mark').attrs['aria-label'], 'Fine');
assert.equal(nodeWithClass(attention, 'start-mark').attrs['aria-label'], 'Attention');
assert.equal(nodeWithClass(none, 'start-mark').attrs['aria-label'], 'No answer');
assert.equal(nodeWithClass(attention, 'start-line-text').textContent, '<script>tag</script>');
assert.equal(nodeWithClass(none, 'start-line-text').textContent, 'The server could not be reached.');
assert.ok(nodeWithClass(fine, 'start-mark-fine'));
assert.ok(nodeWithClass(attention, 'start-mark-attention'));
assert.ok(nodeWithClass(none, 'start-mark-no-answer'));

const waiting = parts.waiting('Checking the models');
assert.equal(waiting.tagName, 'p');
assert.equal(waiting.attrs.role, 'status');
assert.equal(waiting.attrs['aria-live'], 'polite');
assert.ok(waiting.className.includes('start-waiting'));
assert.ok(waiting.className.includes('start-sr'));
assert.equal(waiting.textContent, 'Checking the models');

const error = parts.error('<script>boom</script>');
assert.equal(error.tagName, 'p');
assert.equal(error.className, 'start-error');
assert.equal(error.attrs.role, 'alert');
assert.equal(error.textContent, '<script>boom</script>');
assert.equal(error.children.length, 0);
""")


def test_parts_steps_mark_current_and_only_open_done_steps() -> None:
    _node(r"""
const opened = [];
const sample = [
  { id: 'model_access', title: 'Model access', done: true },
  { id: 'models', title: 'Models', done: false },
  { id: 'project', title: 'Project', done: false },
  { id: 'house_rules', title: 'House rules', done: false },
  { id: 'your_agent', title: 'Your agent', done: false },
  { id: 'watch_it_work', title: 'Watch it work', done: false },
];
const nav = parts.steps(sample, 'models', (id) => opened.push(id));
assert.equal(nav.tagName, 'nav');
assert.equal(nav.attrs['aria-label'], 'Getting started steps');
const buttons = findAll(nav, (item) => item.tagName === 'button' && item.className.includes('start-step'));
assert.equal(buttons.length, 6);
const current = buttons.filter((button) => button.attrs['aria-current'] === 'step');
assert.equal(current.length, 1);
assert.ok(text(current[0]).includes('Models'));
assert.ok(current[0].className.includes('start-step-current'));
assert.equal(buttons[1], current[0]);

const done = buttons[0];
assert.ok(done.className.includes('start-step-done'));
assert.equal(done.disabled, false);
assert.equal(done.attrs['aria-current'], 'false');
assert.ok(text(done).includes('✓'));
done.click();
assert.deepEqual(opened, ['model_access']);

const later = buttons[2];
assert.ok(later.className.includes('start-step-later'));
assert.equal(later.disabled, true);
assert.equal(later.attrs['aria-disabled'], 'true');
later.click();
assert.deepEqual(opened, ['model_access']);

const planted = parts.steps(
  [{ id: 'one', title: '<script>alert(1)</script>', done: false }],
  'one',
  () => {},
);
assert.ok(text(planted).includes('<script>alert(1)</script>'));
assert.equal(find(planted, (item) => item.tagName === 'script'), undefined);
assert.ok(text(planted).includes('snodo start'));
""")


def test_parts_command_copies_and_falls_back_to_selection() -> None:
    _node(r"""
const box = parts.command('snodo config add nvidia');
const code = find(box, (item) => item.tagName === 'code');
const copy = find(box, (item) => item.tagName === 'button');
assert.equal(code.textContent, 'snodo config add nvidia');
assert.equal(copy.textContent, 'Copy');
assert.equal(copy.attrs['aria-label'], 'Copy the command');

const writes = [];
setNavigator({
  clipboard: {
    writeText: async (value) => { writes.push(value); },
  },
});
copy.click();
await Promise.resolve();
await Promise.resolve();
assert.deepEqual(writes, ['snodo config add nvidia']);
assert.equal(copy.textContent, 'Copied');
assert.equal(timers.length, 1);
assert.ok(timers[0].ms > 0);
timers[0].fn();
assert.equal(copy.textContent, 'Copy');

setNavigator({});
timers.length = 0;
selection.ranges = [];
createdRange = null;
copy.click();
assert.ok(createdRange);
assert.equal(createdRange.node, code);
assert.equal(selection.ranges.length, 1);
assert.equal(selection.ranges[0], createdRange);
assert.equal(copy.textContent, 'Copy');
assert.equal(timers.length, 0);

setNavigator({
  clipboard: {
    writeText: async () => { throw new Error('not allowed'); },
  },
});
selection.ranges = [];
createdRange = null;
copy.click();
await Promise.resolve();
await Promise.resolve();
assert.ok(createdRange);
assert.equal(createdRange.node, code);
assert.equal(selection.ranges.length, 1);
assert.equal(copy.textContent, 'Copy');

const planted = parts.command('<script>alert(1)</script>');
const plantedCode = find(planted, (item) => item.tagName === 'code');
assert.equal(plantedCode.textContent, '<script>alert(1)</script>');
assert.equal(find(planted, (item) => item.tagName === 'script'), undefined);
""")


def test_start_parts_source_is_plain_and_never_uses_html() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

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


def _stylesheet_selectors(css: str) -> list[str]:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    selectors: list[str] = []
    index = 0

    def skip_block() -> None:
        nonlocal index
        depth = 1
        while index < len(css) and depth:
            if css[index] == "{":
                depth += 1
            elif css[index] == "}":
                depth -= 1
            index += 1

    def parse() -> None:
        nonlocal index
        while index < len(css):
            while index < len(css) and css[index].isspace():
                index += 1
            if index >= len(css):
                return
            if css[index] == "}":
                index += 1
                return
            start = index
            while index < len(css) and css[index] not in "{}":
                index += 1
            if index >= len(css):
                return
            prelude = css[start:index].strip()
            if css[index] == "}":
                index += 1
                continue
            index += 1
            if prelude.startswith("@"):
                if prelude.startswith(("@media", "@supports", "@layer")):
                    parse()
                else:
                    raise AssertionError(f"unexpected at-rule: {prelude}")
                continue
            selectors.extend(part.strip() for part in prelude.split(",") if part.strip())
            skip_block()

    parse()
    return selectors


def test_stylesheet_rules_all_start_at_start_page() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    selectors = _stylesheet_selectors(css)

    assert selectors
    # The dashboard shell hides its topbar while the getting-started view is
    # shown, so those two rules have to name the shell around the page.
    shell_selectors = {
        "body:has(#view-start:not([hidden])) .topbar",
        "body:has(#view-start:not([hidden])) > main",
    }
    offenders = [
        selector
        for selector in selectors
        if not selector.startswith(".start-page") and selector not in shell_selectors
    ]
    assert offenders == []


def test_stylesheet_uses_theme_tokens_and_accessibility_rules() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")

    for token in (
        "var(--bg)",
        "var(--bg-2)",
        "var(--teal)",
        "var(--text)",
        "var(--text-dim)",
        "var(--text-muted)",
        "var(--serif)",
        "var(--mono)",
        "var(--pass)",
        "var(--abstained)",
        "var(--blocked)",
    ):
        assert token in css
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)
    assert "@import" not in css
    assert not re.search(r"https?://|url\(", css, re.IGNORECASE)
    assert "prefers-reduced-motion: reduce" in css
    assert "max-width: 720px" in css
    heights = [int(value) for value in re.findall(r"min-height:\s*(\d+)px", css)]
    assert heights
    assert min(heights) >= 44
    for class_name in (
        "start-step-current",
        "start-step-done",
        "start-step-later",
        "start-mark-fine",
        "start-mark-attention",
        "start-mark-no-answer",
        "start-waiting",
        "start-error",
        "start-command",
        "start-command-copy",
        "start-sr",
    ):
        assert re.search(rf"\.{re.escape(class_name)}(?:[\s,.#:[>~+]|$)", css), class_name
