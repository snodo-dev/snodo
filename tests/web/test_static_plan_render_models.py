"""Exercise validator model labels in the standalone plan renderer."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_validator_models():
    source = Path(__file__).with_name("test_static_plan_render.py").read_text()
    stub = source.split('    harness = r"""', 1)[1].split('    const detail =', 1)[0]
    harness = stub + r"""
    const nodes = [
      {id:'v1', kind:'agent', role:'validator', label:'security', category:'security', model:'qwen4'},
      {id:'v2', kind:'agent', role:'validator', label:'quality', category:'quality'},
      {id:'v3', kind:'agent', role:'validator', label:'architecture', category:'architecture', model:''},
      {id:'c', kind:'agent', role:'coder', label:'coder-model', model:'ignored'}
    ];
    const host = new Element('div', document);
    const scene = context.window.snodoPlan.render.create(host,
      {width:600, height:300, nodes, edges:[]}, {duration:100, tasks:{}, waves:[]});
    scene.draw(100);
    const groups = host.querySelectorAll('g').filter(g => g.__data__ && g.__data__.kind === 'agent');
    for (const n of nodes) {
      const texts = groups.find(g => g.__data__ === n).querySelectorAll('text');
      assert.equal(texts.length, 2);
      assert.equal(texts[0].textContent, n.role === 'coder' ? 'C' : 'V');
      assert.equal(texts[1].textContent, n.label);
      assert.equal(texts[1].attrs.x, '15');
      assert.ok(texts[1].attrs.fill.includes(n.role === 'coder' ? '--muted' : '--plan-validator-' + n.category));
      const spans = texts[1].querySelectorAll('tspan');
      if (n.id === 'v1') {
        assert.equal(spans.length, 1);
        assert.equal(spans[0].textContent, 'qwen4');
        assert.ok(spans[0].attrs.fill.includes('--muted'));
        assert.ok(Number(spans[0].attrs.dx) > 0);
        assert.equal(spans[0].attrs.x, undefined);
      } else assert.equal(spans.length, 0);
    }
    scene.destroy();
    """
    subprocess.run([NODE, "-e", harness, str(STATIC)], check=True, text=True)
