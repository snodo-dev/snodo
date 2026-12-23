"""Exercise the standalone facts card in a browser-free DOM."""

import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"


def test_safety():
    source = (STATIC / "plan-facts.js").read_text()
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "http://", "https://"):
        assert forbidden not in source


def test_facts_in_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js is not installed")
    harness = r"""
    const assert = require('assert');
    class Element {
      constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.parentNode = null; }
      appendChild(child) { this.children.push(child); child.parentNode = this; }
      removeChild(child) { this.children.splice(this.children.indexOf(child), 1); child.parentNode = null; }
      get firstChild() { return this.children[0]; }
      setAttribute(key, value) { this.attributes[key] = value; }
    }
    global.document = {createElement: tag => new Element(tag)};
    global.window = {snodoPlan: {existing: true}};
    eval(process.argv[1]); eval(process.argv[2]);
    const {compute, create} = window.snodoPlan.facts;
    const detail = {waves: [1, 2], tasks: {a: {}, b: {}},
      usage: {input_tokens: 5000000, output_tokens: 1000000, generation_seconds: 9804},
      events: [
        {type: 'task_merged', task: 'a', files_changed: 100, insertions: 1000, deletions: 1000},
        {type: 'task_merged', task: 'b', files_changed: 6, insertions: 90, deletions: 20},
        {type: 'task_merged', task: 'a', files_changed: 8, insertions: 200, deletions: 40},
        {type: 'task_merged', task: 'plan', files_changed: 14, insertions: 290, deletions: 60},
      ]};
    const timeline = {tasks: {a: {agents: Array(24)}, b: {agents: Array(24)}},
      timing: {seconds: 780, running: false}};
    const rows = compute(detail, timeline);
    assert.deepStrictEqual(rows.map(r => [r.label, r.value, r.unit || '']), [
      ['Waves', '2', ''], ['Tasks', '2', ''], ['Agents dispatched', '48', ''],
      ['Elapsed', '13 min', ''], ['Tokens in', '5.0', 'M'], ['Tokens out', '1.0', 'M'],
      ['Throughput', '102', 'tok/s'], ['Files changed', '14', ''], ['Lines changed', '+290 -60', ''],
    ]);
    for (const usage of [null, {}, {input_tokens: null, output_tokens: null, generation_seconds: null}]) {
      const labels = compute({...detail, usage}, timeline).map(r => r.label);
      assert(!labels.includes('Tokens in') && !labels.includes('Tokens out') && !labels.includes('Throughput'));
    }
    assert.deepStrictEqual(compute({}, {}), []);
    assert.strictEqual(compute({}, {timing: {running: true, start: 100}}, 160)[0].value, '1 min');
    assert.deepStrictEqual(compute({usage: {input_tokens: 0, output_tokens: 999, generation_seconds: 0}}, {}).map(r => r.value), ['0', '999']);
    assert.doesNotThrow(() => compute({waves: 1, tasks: [], events: [null]}, {tasks: {x: null}, timing: null}));
    const host = new Element('host'), card = create(host);
    assert(host.children[0].hidden);
    card.update(detail, timeline);
    const section = host.children[0], body = section.children[1].children[0];
    assert(!section.hidden); assert.strictEqual(body.children.length, 9);
    assert.strictEqual(body.children[0].children[0].attributes.scope, 'row');
    const lines = body.children[8].children[1].children;
    assert.strictEqual(lines[0].textContent, '+290'); assert.strictEqual(lines[1].textContent, ' -60');
    assert.strictEqual(lines[0].className, 'plan-facts-add'); assert.strictEqual(lines[1].className, 'plan-facts-del');
    card.update({}, {}); assert(section.hidden); assert.strictEqual(body.children.length, 0);
    card.destroy(); card.destroy(); assert.strictEqual(host.children.length, 0);
    """
    subprocess.run(
        [node, "-e", harness, (STATIC / "plan-duration.js").read_text(), (STATIC / "plan-facts.js").read_text()],
        check=True, text=True,
    )
