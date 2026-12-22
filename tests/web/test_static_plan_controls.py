"""Exercise replay controls with a small browser-free DOM."""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-controls.js"


def test_script_contract():
    source = SCRIPT.read_text()
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
        assert forbidden not in source
    for required in ("requestAnimationFrame", "cancelAnimationFrame", "prefers-reduced-motion", "window.snodoPlan.controls"):
        assert required in source


def test_controls_in_node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    harness = r"""
    const assert = require('assert');
    class Element {
      constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.attributes = {}; }
      appendChild(child) { this.children.push(child); }
      removeChild(child) { this.children.splice(this.children.indexOf(child), 1); }
      addEventListener(name, callback) { this.listeners[name] = callback; }
      setAttribute(name, value) { this.attributes[name] = value; }
      fire(name) { this.listeners[name](); }
    }
    global.document = {createElement: tag => new Element(tag)};
    let reduced = true, nextId = 0;
    const frames = new Map();
    global.window = {snodoPlan: {existing: true}, matchMedia: () => ({matches: reduced})};
    global.requestAnimationFrame = cb => { frames.set(++nextId, cb); return nextId; };
    global.cancelAnimationFrame = id => frames.delete(id);
    function frame(t) { const [id, cb] = frames.entries().next().value; frames.delete(id); cb(t); }
    eval(process.argv[1]);
    const host = new Element('host'), changes = [];
    const controls = window.snodoPlan.controls.create(host, {duration: 100, onTime: t => changes.push(t)});
    assert(window.snodoPlan.existing);
    assert.strictEqual(controls.getTime(), 100);
    assert.deepStrictEqual(changes, [100]);
    const bar = host.children[0], [toggle, autoplayLabel, restart, label, slow, normal, fast] = bar.children;
    assert.strictEqual(toggle.textContent, 'Replay');
    assert.strictEqual(autoplayLabel.textContent, 'Autoplay');
    const autoplay = autoplayLabel.children[0];
    assert.strictEqual(autoplay.type, 'checkbox');
    assert.strictEqual(autoplay.checked, true);
    assert.strictEqual(frames.size, 0);
    assert.strictEqual(label.textContent, 'Replay position');
    assert.strictEqual(normal.attributes['aria-pressed'], 'true');
    controls.setTime(200); assert.strictEqual(controls.getTime(), 100);
    controls.setTime(-1); assert.strictEqual(controls.getTime(), 0);
    controls.setTime(50); controls.restart(); assert.strictEqual(controls.getTime(), 0);
    fast.fire('click'); assert.strictEqual(fast.attributes['aria-pressed'], 'true');
    assert.strictEqual(normal.attributes['aria-pressed'], 'false');
    toggle.fire('click'); assert.strictEqual(toggle.textContent, 'Pause');
    frame(10); frame(30); assert.strictEqual(controls.getTime(), 40);
    label.children[0].value = '75'; label.children[0].fire('input');
    assert.strictEqual(controls.getTime(), 75); assert.strictEqual(frames.size, 0);
    controls.play(); frame(100); frame(120);
    assert.strictEqual(controls.getTime(), 100); assert.strictEqual(toggle.textContent, 'Replay');
    assert.strictEqual(frames.size, 0);
    controls.setDuration(30); assert.strictEqual(controls.getTime(), 30);
    restart.fire('click'); assert.strictEqual(controls.getTime(), 0);
    controls.play(); assert.strictEqual(frames.size, 1);
    controls.destroy(); assert.strictEqual(frames.size, 0); assert.strictEqual(host.children.length, 0);
    reduced = false;
    const other = window.snodoPlan.controls.create(host, {duration: 5, onTime: () => {}});
    const [otherToggle, otherAutoplayLabel] = host.children[0].children;
    const otherAutoplay = otherAutoplayLabel.children[0];
    assert.strictEqual(other.getTime(), 0);
    assert.strictEqual(otherAutoplay.checked, true);
    assert.strictEqual(otherToggle.textContent, 'Pause');
    assert.strictEqual(frames.size, 1);
    otherAutoplay.checked = false; otherAutoplay.fire('change');
    assert.strictEqual(otherToggle.textContent, 'Pause');
    assert.strictEqual(frames.size, 1);
    const laterHost = new Element('host');
    const later = window.snodoPlan.controls.create(laterHost, {duration: 5, onTime: () => {}});
    const [laterToggle, laterAutoplayLabel] = laterHost.children[0].children;
    assert.strictEqual(laterAutoplayLabel.children[0].checked, false);
    assert.strictEqual(laterToggle.textContent, 'Play');
    assert.strictEqual(frames.size, 1);
    other.destroy(); later.destroy();
    assert.strictEqual(frames.size, 0);
    const freshHost = new Element('host');
    const disabled = window.snodoPlan.controls.create(freshHost, {duration: 5, onTime: () => {}});
    const checkbox = freshHost.children[0].children[1].children[0];
    checkbox.checked = true; checkbox.fire('change');
    disabled.destroy();
    const empty = window.snodoPlan.controls.create(host, {duration: 0, onTime: () => {}});
    assert.strictEqual(host.children[0].children[0].textContent, 'Replay');
    assert.strictEqual(frames.size, 0); empty.destroy();
    """
    subprocess.run([node, "-e", harness, SCRIPT.read_text()], check=True, text=True)
