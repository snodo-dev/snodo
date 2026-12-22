"""Exercise the browser-only timeline strip with a minimal D3 selection."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


def test_safe_script():
    source = (STATIC / "plan-strip.js").read_text()
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "http://", "https://"):
        assert forbidden not in source


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_strip():
    harness = r"""
    const fs = require('fs'), vm = require('vm'), assert = require('assert');
    class Selection {
      constructor(tag) { this.tag = tag; this.children = []; this.attrs = {}; this.value = ''; }
      append(tag) { const child = new Selection(tag); this.children.push(child); return child; }
      attr(key, value) { this.attrs[key] = value; return this; }
      text(value) { this.value = value; return this; }
    }
    const context = {window: {}}; vm.createContext(context);
    for (const name of ['plan-duration.js', 'plan-strip.js'])
      vm.runInContext(fs.readFileSync(process.argv[1] + '/' + name, 'utf8'), context);
    const draw = context.window.snodoPlan.strip.draw;
    const svg = new Selection('svg'), layout = {strip: {x1: 20, x2: 420, y: 100}};
    assert.equal(draw(svg, layout, {start: null}), null);
    assert.equal(draw(svg, {}, {start: 0}), null);
    assert.equal(svg.children.length, 0);
    const timing = {start: 0, end: 4320, mergedAt: 4000, seconds: 4320, running: false,
      waves: [{id: 1, start: 100, end: 1000, seconds: 900},
              {id: 2, start: 2000, end: 3000, seconds: 1000}]};
    const group = draw(svg, layout, timing);
    assert.equal(group.attrs.class, 'plan-strip');
    const ofClass = (g, name) => g.children.filter(c => c.attrs.class === name);
    const bars = ofClass(group, 'plan-strip-wave');
    assert.equal(bars.length, 2);
    assert.equal(bars[0].attrs.x, 20 + 400 * 100 / 4320);
    assert.ok(Math.abs(bars[0].attrs.width - 400 * 900 / 4320) < 1e-9);
    assert.equal(ofClass(group, 'plan-strip-mark').length, 2);
    const texts = group.children.map(c => c.value);
    assert.ok(texts.some(t => t.startsWith('Worktree created ')));
    assert.ok(texts.some(t => t.startsWith('Merged to main ')));
    assert.ok(texts.includes('Total 1 h 12 min'));
    assert.ok(texts.includes('Wave 1 15 min'));
    const running = draw(new Selection('svg'), layout, {...timing, end: null, seconds: null, running: true});
    assert.equal(ofClass(running, 'plan-strip-total')[0].value, '1 h 7 min so far');
    const close = draw(new Selection('svg'), layout, {...timing, waves: [
      {id: 1, start: 100, end: 101, seconds: 1}, {id: 2, start: 102, end: 103, seconds: 1}]});
    const labels = ofClass(close, 'plan-strip-wave-label');
    assert.notEqual(labels[0].attrs.y, labels[1].attrs.y);
    assert.equal(ofClass(close, 'plan-strip-wave')[0].attrs.width, 4);
    """
    subprocess.run([NODE, "-e", harness, str(STATIC)], check=True, text=True)
