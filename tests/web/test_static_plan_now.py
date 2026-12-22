"""Exercise the running-task cards with a minimal browser DOM."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-now.js"


def test_script_contract():
    source = SCRIPT.read_text()
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "fetch", "setTimeout",
                      "setInterval", "http://", "https://"):
        assert forbidden not in source
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", source)


def test_now_cards_in_node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    harness = r"""
    const assert = require('assert');
    class Element {
      constructor(tag) { this.tag = tag; this.children = []; this.className = ''; this.textContent = ''; }
      append(...nodes) { this.children.push(...nodes); }
      replaceChildren(...nodes) { this.children = nodes; }
      get classList() { return {add: name => {
        if (!this.className.split(' ').includes(name)) this.className = (this.className + ' ' + name).trim();
      }}; }
    }
    global.document = {createElement: tag => new Element(tag)};
    global.window = {};
    eval(process.argv[1]);
    const host = new Element('div'), view = window.snodoPlan.now.create(host);
    const find = (node, name) => node.children.find(child => child.className === name);
    const tasks = {
      beta: {status: 'in_progress', runs: [{started_at: 10}, {started_at: 100}]},
      done: {status: 'done', runs: []},
      alpha: {status: 'running', runs: [{started_at: 200}]},
    };
    view.update({tasks, now: {beta: {model: '<model>', source: 'jev', job_id: 'j1',
      files: ['a.py', 'b.py'], last_line: '<unsafe>'}}});
    assert.strictEqual(host.className, 'plan-now');
    assert.strictEqual(host.children.length, 2);
    const [first, second] = host.children;
    assert.strictEqual(first.className, 'plan-now-card');
    assert.strictEqual(find(first, 'plan-now-title').textContent, 'beta');
    assert.strictEqual(find(second, 'plan-now-title').textContent, 'alpha');
    assert.strictEqual(find(first, 'plan-now-attempt').textContent, 'attempt 2');
    assert.strictEqual(find(second, 'plan-now-attempt').textContent, 'attempt 1');
    assert.strictEqual(find(first, 'plan-now-model').textContent, '<model> via jev');
    assert.strictEqual(find(first, 'plan-now-job').textContent, 'j1');
    assert.strictEqual(find(first, 'plan-now-files').textContent, 'a.py, b.py');
    assert.strictEqual(find(first, 'plan-now-log').textContent, '<unsafe>');
    assert.ok(find(first, 'plan-now-start').textContent);
    assert.ok(find(second, 'plan-now-clock').textContent);
    assert.strictEqual(find(second, 'plan-now-model'), undefined);
    view.tick(145);
    assert.strictEqual(find(first, 'plan-now-clock').textContent, '45s');
    view.tick(522);
    assert.strictEqual(find(first, 'plan-now-clock').textContent, '7m 2s');
    assert.strictEqual(find(second, 'plan-now-clock').textContent, '5m 22s');
    view.update({tasks: {done: tasks.done}});
    assert.strictEqual(host.children.length, 0);
    view.tick(900);
    view.update({tasks});
    view.destroy();
    assert.strictEqual(host.children.length, 0);
    view.tick(1000);
    assert.strictEqual(host.children.length, 0);
    view.update({tasks: {missing: {status: 'running', runs: []}}});
    assert.strictEqual(find(host.children[0], 'plan-now-attempt').textContent, 'attempt 0');
    assert.strictEqual(find(host.children[0], 'plan-now-clock'), undefined);
    """
    subprocess.run([node, "-e", harness, SCRIPT.read_text()], check=True, text=True)
