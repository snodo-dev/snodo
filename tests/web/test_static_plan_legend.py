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
    "intent", "plan", "wave", "task", "coder", "validator-security", "validator-architecture",
    "validator-quality", "validator-acceptance", "merge",
    "integration", "link-message", "link-plan", "main", "pass", "warn", "fail",
)
LABELS = (
    "intent", "plan", "wave", "task", "coder agent", "validator: security",
    "validator: architecture", "validator: quality", "validator: acceptance",
    "validator: review", "merge point", "integration branch", "recon (inferred from timing)",
    "linked message", "linked plan (other project)",
    "main", "agent working", "agent finished",
    "pass", "warn", "fail",
    "Click a plan, wave, task or agent to see what happened",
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
    assert.strictEqual(root.children.length, 22);
    assert.strictEqual(root.children[21].style.flexBasis, "100%");
    assert.strictEqual(root.children[21].textContent,
      "Click a plan, wave, task or agent to see what happened");
    const labels = root.children.slice(0, 21).map(item => {
      assert.strictEqual(item.children[0].attributes['aria-hidden'], 'true');
      assert.match(item.children[0].style.values['--swatch'], /^var\(--plan-[a-z-]+(?:, #[0-9a-f]{6})?\)$/);
      return item.children[1].textContent;
    });
    assert.deepStrictEqual(labels, ['intent', 'plan', 'wave', 'task', 'coder agent',
      'validator: security', 'validator: architecture', 'validator: quality',
      'validator: acceptance', 'validator: review', 'merge point', 'integration branch',
      'recon (inferred from timing)', 'linked message', 'linked plan (other project)', 'main',
      'agent working (pie fills)', 'agent finished (solid)', 'pass', 'warn', 'fail']);
    for (const [index, category] of ['security', 'architecture', 'quality', 'acceptance'].entries()) {
      const swatch = root.children[index + 5].children[0];
      assert.strictEqual(swatch.className, 'plan-legend-swatch plan-legend-circle');
      assert.strictEqual(swatch.style.values['--swatch'], `var(--plan-validator-${category})`);
    }
    assert.strictEqual(root.children[9].children[0].className,
      'plan-legend-swatch plan-legend-circle');
    assert.strictEqual(root.children[9].children[0].style.values['--swatch'],
      'var(--plan-validator-acceptance)');
    assert.strictEqual(root.children[10].children[0].style.values['--swatch'],
      'var(--plan-merge)');
    assert.strictEqual(root.children[12].children[0].style.values['--swatch'],
      'var(--plan-merge)');
    assert.strictEqual(root.children[12].children[0].className,
      'plan-legend-swatch plan-legend-box');
    assert.strictEqual(root.children[13].children[0].style.values['--swatch'],
      'var(--plan-link-message, #476e61)');
    assert.strictEqual(root.children[14].children[0].style.values['--swatch'],
      'var(--plan-link-plan, #795b46)');
    legend.destroy();
    assert.strictEqual(host.children.length, 0);
    """
    subprocess.run([node, "-e", harness, SCRIPT.read_text()], check=True, text=True)
