"""Verify Plan replay autoplay links and the controls' persisted preference."""

import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"


def test_plan_autoplay_route_contract():
    source = (STATIC / "plan.js").read_text()
    assert 'new URLSearchParams(location.hash.split("?")[1] || "")' in source
    assert 'const autoplay = params.get("autoplay") === "1";' in source
    assert 'const key = new URLSearchParams({ project, plan }).toString();' in source
    assert 'window.snodoPlan.mount(container, { project, plan, withLinks: true, autoplay })' in source
    assert 'duration: timeline.duration, autoplay, onTime:' in source
    for script in (source, (STATIC / "plan-controls.js").read_text()):
        for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "http://", "https://"):
            assert forbidden not in script


def test_autoplay_option_in_node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    harness = r"""
    const assert = require('assert');
    class Element {
      constructor() { this.children = []; this.listeners = {}; }
      appendChild(child) { this.children.push(child); }
      removeChild(child) { this.children.splice(this.children.indexOf(child), 1); }
      addEventListener(name, callback) { this.listeners[name] = callback; }
      setAttribute() {}
      fire(name) { this.listeners[name](); }
    }
    global.document = {createElement: () => new Element()};
    let reduced = false, nextId = 0;
    const frames = new Map();
    global.window = {matchMedia: () => ({matches: reduced})};
    global.requestAnimationFrame = cb => { frames.set(++nextId, cb); return nextId; };
    global.cancelAnimationFrame = id => frames.delete(id);
    eval(process.argv[1]);
    function create(options) {
      const host = new Element();
      const controls = window.snodoPlan.controls.create(host, {onTime: () => {}, ...options});
      const [toggle, label] = host.children[0].children;
      return {controls, toggle, checkbox: label.children[0]};
    }
    const first = create({duration: 10});
    first.checkbox.checked = false; first.checkbox.fire('change'); first.controls.destroy();
    const unchanged = create({duration: 10});
    assert.strictEqual(unchanged.checkbox.checked, false);
    assert.strictEqual(unchanged.toggle.textContent, 'Play');
    assert.strictEqual(frames.size, 0); unchanged.controls.destroy();
    const forced = create({duration: 10, autoplay: true});
    assert.strictEqual(forced.checkbox.checked, true);
    assert.strictEqual(forced.toggle.textContent, 'Pause');
    assert.strictEqual(frames.size, 1); forced.controls.destroy();
    const empty = create({duration: 0, autoplay: true});
    assert.strictEqual(empty.checkbox.checked, true);
    assert.strictEqual(empty.toggle.textContent, 'Replay');
    assert.strictEqual(frames.size, 0); empty.controls.destroy();
    reduced = true;
    const motion = create({duration: 10, autoplay: true});
    assert.strictEqual(motion.checkbox.checked, true);
    assert.strictEqual(motion.controls.getTime(), 10);
    assert.strictEqual(motion.toggle.textContent, 'Replay');
    assert.strictEqual(frames.size, 0); motion.controls.destroy();
    """
    subprocess.run([node, "-e", harness, (STATIC / "plan-controls.js").read_text()], check=True, text=True)
