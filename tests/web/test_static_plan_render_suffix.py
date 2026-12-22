"""Exercise validator suffix labels in the standalone plan renderer."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_validator_suffixes():
    source = Path(__file__).with_name("test_static_plan_render.py").read_text()
    stub = source.split('    harness = r"""', 1)[1].split('    const detail =', 1)[0]
    harness = stub + r"""
    const nodes = [
      {id:'suffix', kind:'agent', role:'validator', label:'security', suffix:'jev:qwen4 (p 0.85)'},
      {id:'both', kind:'agent', role:'validator', label:'quality', suffix:'qwen4', model:'old-model'},
      {id:'model', kind:'agent', role:'validator', label:'architecture', model:'legacy'},
      {id:'empty', kind:'agent', role:'validator', label:'acceptance'},
      {id:'coder', kind:'agent', role:'coder', label:'coder', suffix:'ignored', model:'ignored'}
    ];
    const expected = {suffix:'jev:qwen4 (p 0.85)', both:'qwen4', model:'legacy'};
    const host = new Element('div', document);
    const scene = context.window.snodoPlan.render.create(host,
      {width:600, height:300, nodes, edges:[]}, {duration:100, tasks:{}, waves:[]});
    scene.draw(100);
    const groups = host.querySelectorAll('g').filter(g => g.__data__ && g.__data__.kind === 'agent');
    for (const n of nodes) {
      const texts = groups.find(g => g.__data__ === n).querySelectorAll('text');
      assert.equal(texts.length, 2);
      assert.equal(texts[1].textContent, n.label);
      const spans = texts[1].querySelectorAll('tspan');
      if (expected[n.id]) {
        assert.equal(spans.length, 1);
        assert.equal(spans[0].textContent, expected[n.id]);
        assert.equal(spans[0].attrs.dx, '4');
        assert.ok(spans[0].attrs.fill.includes('--muted'));
        assert.equal(spans[0].attrs.x, undefined);
      } else assert.equal(spans.length, 0);
    }
    scene.destroy();
    """
    subprocess.run([NODE, "-e", harness, str(STATIC)], check=True, text=True)
