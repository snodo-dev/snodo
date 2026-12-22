"""Contract and keyboard checks for the plan stage modal."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-modal.js"


def test_script_contract():
    source = SCRIPT.read_text()
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
        assert forbidden not in source
    assert not re.search(r"(?:https?:)?//|url\s*\(", source, re.IGNORECASE)
    for required in ("window.snodoPlan.modal = { create }", "Escape", '"role"', '"aria-modal"', "textContent"):
        assert required in source


def test_modal_in_node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    harness = r"""
    const assert = require('assert');
    class Element {
      constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.listeners = {}; }
      append(...children) { for (const child of children) { this.children.push(child); child.parent = this; } }
      replaceChildren(...children) { this.children = []; this.append(...children); }
      setAttribute(key, value) { this.attributes[key] = value; }
      addEventListener(name, callback) { this.listeners[name] = callback; }
      remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); }
      focus() { document.activeElement = this; }
      fire(name, event = {}) { this.listeners[name](event); }
    }
    const listeners = {};
    global.document = {body: new Element('body'), createElement: tag => new Element(tag),
      addEventListener: (name, fn) => { listeners[name] = fn; },
      removeEventListener: name => { delete listeners[name]; }};
    global.window = {snodoPlan: {existing: true}};
    eval(process.argv[1]);
    const trigger = new Element('button'); trigger.focus();
    const modal = window.snodoPlan.modal.create();
    modal.open('Initial');
    const backdrop = document.body.children[0], dialog = backdrop.children[0];
    const [header, body] = dialog.children, [heading, button] = header.children;
    assert.strictEqual(dialog.attributes.role, 'dialog');
    assert.strictEqual(dialog.attributes['aria-modal'], 'true');
    assert.strictEqual(dialog.attributes['aria-labelledby'], heading.id);
    assert.strictEqual(document.activeElement, button);
    assert.strictEqual(body.children[0].textContent, 'Loading…');
    modal.open('Again'); assert.strictEqual(document.body.children.length, 1);
    modal.show({title: '<stage>', kind: 'task', events: [
      {t: 2, type: 'second', validators: ['v'], branch: 'branch', merge_sha: 'abc'},
      {t: 1, type: 'first', phase: 'p', outcome: 'ok'}],
      log: {source: 'audit', text: '<unsafe>', truncated: true}});
    assert.strictEqual(heading.textContent, '<stage>');
    assert.match(body.children[1].children[0].textContent, /first/);
    assert.match(body.children[1].children[1].textContent, /merge_sha: abc/);
    assert.strictEqual(body.children[3].textContent, '<unsafe>');
    assert.match(body.children[4].textContent, /cut to its last part/);
    modal.show({title: 'No log', events: [], log: null, note: 'Unavailable'});
    assert.strictEqual(body.children[1].textContent, 'Unavailable');
    modal.fail('Failed'); assert.strictEqual(body.children[0].textContent, 'Failed');
    let prevented = false;
    listeners.keydown({key: 'Tab', shiftKey: true, preventDefault: () => { prevented = true; }});
    assert(prevented); assert.strictEqual(document.activeElement, button);
    listeners.keydown({key: 'Escape', preventDefault: () => {}});
    assert.strictEqual(document.body.children.length, 0); assert.strictEqual(document.activeElement, trigger);
    modal.open('Backdrop');
    document.body.children[0].fire('click', {target: document.body.children[0]});
    assert.strictEqual(document.activeElement, trigger);
    modal.open('Button'); document.body.children[0].children[0].children[0].children[1].fire('click');
    assert.strictEqual(document.body.children.length, 0);
    modal.close(); modal.show({}); modal.fail('ignored');
    """
    subprocess.run([node, "-e", harness, SCRIPT.read_text()], check=True, text=True)
