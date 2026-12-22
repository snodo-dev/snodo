"""Browser-independent contract checks for the live plan dialog."""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-live-modal.js"


def test_script_contract():
    source = SCRIPT.read_text()
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "fetch("):
        assert forbidden not in source


def test_live_modal_in_node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    harness = r"""
    const assert = require('assert');
    class Element {
      constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.listeners = {}; }
      append(...children) { for (const child of children) { this.children.push(child); child.parent = this; } }
      setAttribute(key, value) { this.attributes[key] = value; }
      addEventListener(name, fn) { this.listeners[name] = fn; }
      remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); }
      focus() { document.activeElement = this; }
      getClientRects() { return [1]; }
      querySelectorAll() { return this.children.flatMap(child =>
        (child.tag === 'button' || child.tag === 'a' ? [child] : []).concat(child.querySelectorAll())); }
      fire(name, event = {}) { this.listeners[name](event); }
    }
    const listeners = {}, timers = new Map(), mounts = [];
    let nextTimer = 0;
    global.setInterval = (fn, delay) => { const id = ++nextTimer; timers.set(id, {fn, delay}); return id; };
    global.clearInterval = id => timers.delete(id);
    global.document = {body: new Element('body'), hidden: false, createElement: tag => new Element(tag),
      addEventListener: (name, fn) => { listeners[name] = fn; },
      removeEventListener: name => { delete listeners[name]; }};
    global.location = {hash: ''};
    global.window = {snodoPlan: {mount: (body, options) => {
      const item = {body, options, refreshes: 0, destroys: 0}; mounts.push(item);
      const link = new Element('a'); body.append(link); item.link = link;
      return {refresh: () => item.refreshes++, destroy: () => item.destroys++};
    }}};
    eval(process.argv[1]);
    const trigger = new Element('button'); trigger.focus();
    const open = window.snodoPlan.liveModal.open;
    const first = open({project: 'project', plan: '<plan>'});
    let backdrop = document.body.children[0], dialog = backdrop.children[0];
    const [header, body] = dialog.children, [heading, button] = header.children;
    assert.strictEqual(dialog.attributes.role, 'dialog');
    assert.strictEqual(dialog.attributes['aria-modal'], 'true');
    assert.strictEqual(dialog.attributes['aria-labelledby'], heading.id);
    assert.strictEqual(heading.textContent, '<plan>');
    assert.strictEqual(mounts[0].body, body);
    assert.strictEqual(mounts[0].options.project, 'project');
    assert.strictEqual(mounts[0].options.plan, '<plan>');
    assert.strictEqual(document.activeElement, button);
    assert.strictEqual(mounts[0].refreshes, 1);
    assert.strictEqual(timers.size, 1);
    assert.strictEqual([...timers.values()][0].delay, 5000);
    [...timers.values()][0].fn(); assert.strictEqual(mounts[0].refreshes, 2);
    document.hidden = true; [...timers.values()][0].fn(); assert.strictEqual(mounts[0].refreshes, 2);
    document.hidden = false;
    let prevented = false;
    listeners.keydown({key: 'Tab', shiftKey: true, preventDefault: () => { prevented = true; }});
    assert(prevented); assert.strictEqual(document.activeElement, mounts[0].link);
    listeners.keydown({key: 'Tab', preventDefault: () => {}}); assert.strictEqual(document.activeElement, button);
    backdrop.fire('click', {target: dialog}); assert.strictEqual(document.body.children.length, 1);
    listeners.keydown({key: 'Escape', preventDefault: () => {}});
    assert.strictEqual(document.body.children.length, 0); assert.strictEqual(document.activeElement, trigger);
    assert.strictEqual(timers.size, 0); assert.strictEqual(mounts[0].destroys, 1);
    first.close(); assert.strictEqual(mounts[0].destroys, 1);
    open({project: 'p', plan: 'second'});
    const secondBackdrop = document.body.children[0];
    open({project: 'p', plan: 'third'});
    assert.strictEqual(mounts[1].destroys, 1); assert.strictEqual(timers.size, 1);
    assert.strictEqual(document.body.children.length, 1);
    secondBackdrop.fire('click', {target: secondBackdrop});
    assert.strictEqual(document.body.children.length, 1);
    backdrop = document.body.children[0]; backdrop.fire('click', {target: backdrop});
    assert.strictEqual(mounts[2].destroys, 1); assert.strictEqual(timers.size, 0);
    assert.strictEqual(document.activeElement, trigger);
    open({project: 'p', plan: 'fourth'});
    document.body.children[0].children[0].children[0].children[1].fire('click');
    assert.strictEqual(mounts[3].destroys, 1); assert.strictEqual(timers.size, 0);
    open({project: 'p', plan: 'fifth'});
    mounts[4].options.onSelectPlan('other & plan', 'other project');
    assert.strictEqual(location.hash, '/plan?project=other+project&plan=other+%26+plan');
    assert.strictEqual(mounts[4].destroys, 1); assert.strictEqual(timers.size, 0);
    open({project: 'fallback', plan: 'sixth'});
    mounts[5].options.onSelectPlan('next');
    assert.strictEqual(location.hash, '/plan?project=fallback&plan=next');
    assert.strictEqual(document.body.children.length, 0);
    """
    subprocess.run([node, "-e", harness, SCRIPT.read_text()], check=True, text=True)
