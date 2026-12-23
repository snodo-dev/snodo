"""Check marker label placement with a minimal D3 selection."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_marker_label_rows():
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
    const layout = {strip: {x1: 20, x2: 420, y: 100}};
    function labels(mergedAt) {
      const group = draw(new Selection('svg'), layout, {start: 0, end: 400, mergedAt});
      const result = group.children.filter(c => c.attrs.class === 'plan-strip-marker-label');
      assert.equal(result.length, 2);
      assert.ok(result[0].value.startsWith('Worktree created '));
      assert.ok(result[1].value.startsWith('Merged to main '));
      assert.equal(result[0].attrs.y, 90);
      return result;
    }
    const close = labels(5);
    assert.equal(close[1].attrs.y, 76);
    const far = labels(400);
    assert.equal(far[1].attrs.y, 90);
    const clamped = labels(-1);
    assert.equal(clamped[1].attrs.x, layout.strip.x1);
    assert.equal(clamped[1].attrs.y, 76);
    """
    subprocess.run([NODE, "-e", harness, str(STATIC)], check=True, text=True)
