"""Exercise agent label halos in the standalone plan renderer."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_agent_label_halos():
    source = Path(__file__).with_name("test_static_plan_render.py").read_text()
    stub = source.split('    harness = r"""', 1)[1].split('    const detail =', 1)[0]
    harness = stub + r"""
    const nodes = [
      {id:'c', kind:'agent', role:'coder', label:'coder-model'},
      {id:'v', kind:'agent', role:'validator', label:'security', category:'security', suffix:'50%'}
    ];
    const host = new Element('div', document);
    const scene = context.window.snodoPlan.render.create(host,
      {width:600, height:300, nodes, edges:[]}, {duration:100, tasks:{}, waves:[]});
    scene.draw(100);
    const groups = host.querySelectorAll('g').filter(g => g.__data__ && g.__data__.kind === 'agent');
    assert.equal(groups.length, nodes.length);
    for (const n of nodes) {
      const texts = groups.find(g => g.__data__ === n).querySelectorAll('text');
      assert.equal(texts.length, 2);
      const label = texts[1];
      assert.equal(label.attrs.stroke, 'var(--surface, #ffffff)');
      assert.equal(label.attrs['stroke-width'], '3');
      assert.equal(label.attrs['paint-order'], 'stroke');
      assert.equal(label.attrs.fill, n.role === 'coder' ? 'var(--muted, #667085)' :
        'var(--plan-validator-security, #a8470f)');
      assert.equal(label.textContent, n.label);
      if (n.role === 'validator') {
        const spans = label.querySelectorAll('tspan');
        assert.equal(spans.length, 1);
        assert.equal(spans[0].textContent, '50%');
        assert.equal(spans[0].attrs.fill, 'var(--muted, #667085)');
      }
    }
    scene.destroy();
    """
    subprocess.run([NODE, "-e", harness, str(STATIC)], check=True, text=True)
