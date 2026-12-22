"""Contract and DOM checks for the plan graph legend."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
SCRIPT = STATIC / "plan-legend.js"
STYLE = STATIC / "plan.css"
COLORS = (
    "intent", "plan", "wave", "task", "coder", "validator", "merge",
    "integration", "main", "pass", "warn", "fail",
)
LABELS = (
    "intent", "plan", "wave", "task", "coder agent", "validator agent",
    "merge point", "integration branch", "main", "agent working", "agent finished",
    "pass", "warn", "fail",
)


def test_static_contract():
    script, style = SCRIPT.read_text(), STYLE.read_text()
    for source in (script, style):
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
            assert forbidden not in source
        assert not re.search(r"(?:https?:)?//|url\s*\(", source, re.IGNORECASE)
    assert "window.snodoPlan.legend = { create }" in script
    for label in LABELS:
        assert label in script
    for color in COLORS:
        assert len(re.findall(rf"--plan-{color}\s*:", style)) >= 2


def test_legend_dom():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    harness = r"""
    const assert = require('assert');
    class Element {
      constructor() { this.children = []; this.attributes = {}; this.style = {values: {},
        setProperty: (name, value) => { this.style.values[name] = value; }}; }
      appendChild(child) { this.children.push(child); child.parent = this; }
      setAttribute(name, value) { this.attributes[name] = value; }
      remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); }
    }
    global.document = {createElement: () => new Element()};
    global.window = {snodoPlan: {existing: true}};
    eval(process.argv[1]);
    const host = new Element(), legend = window.snodoPlan.legend.create(host);
    assert(window.snodoPlan.existing);
    const root = host.children[0];
    assert.strictEqual(root.attributes['aria-label'], 'Plan graph legend');
    assert.strictEqual(root.children.length, 14);
    const labels = root.children.map(item => {
      assert.strictEqual(item.children[0].attributes['aria-hidden'], 'true');
      assert.match(item.children[0].style.values['--swatch'], /^var\(--plan-[a-z]+\)$/);
      return item.children[1].textContent;
    });
    assert.deepStrictEqual(labels, ['intent', 'plan', 'wave', 'task', 'coder agent',
      'validator agent', 'merge point', 'integration branch', 'main',
      'agent working (pie fills)', 'agent finished (solid)', 'pass', 'warn', 'fail']);
    legend.destroy();
    assert.strictEqual(host.children.length, 0);
    """
    subprocess.run([node, "-e", harness, SCRIPT.read_text()], check=True, text=True)
