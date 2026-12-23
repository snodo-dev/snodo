"""Exercise running and pending classes in standalone plan scenes."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_running_and_pending_classes():
    source = Path(__file__).with_name("test_static_plan_render.py").read_text()
    stub = source.split('    harness = r"""', 1)[1].split('    const detail =', 1)[0]
    harness = stub + r"""
    const nodes = [
      {id:'source', kind:'task', label:'Source', x:10, y:50},
      {id:'running', kind:'task', label:'Running', x:100, y:50, running:true},
      {id:'pending', kind:'agent', role:'validator', label:'Pending', x:200, y:50, pending:true},
      {id:'ordinary', kind:'task', label:'Ordinary', x:300, y:50},
      {id:'both', kind:'task', label:'Both', x:400, y:50, running:true, pending:true}
    ];
    const edges = [{from:'source', to:'running'}, {from:'running', to:'ordinary'},
      {from:'source', to:'missing'}];
    const timeline = {duration:100, tasks:{}, waves:[]};
    const host = new Element('div', document);
    const scene = context.window.snodoPlan.render.create(host, {width:500, height:100, nodes, edges}, timeline);
    const groups = host.querySelectorAll('g').filter(g => (g.attrs.class || '').startsWith('plan-node '));
    const group = id => groups.find(g => g.__data__.id === id);
    const classes = el => (el.attrs.class || '').split(/\s+/).filter(Boolean);
    const paths = host.querySelectorAll('path').filter(p => edges.includes(p.__data__) && p.attrs.class !== 'arrow');
    const edge = target => paths.find(p => p.__data__.to === target);
    const check = () => {
      assert.ok(classes(group('running')).includes('plan-node-running'));
      assert.ok(classes(group('pending')).includes('plan-node-pending'));
      assert.ok(classes(group('both')).includes('plan-node-running'));
      assert.ok(classes(group('both')).includes('plan-node-pending'));
      assert.ok(classes(edge('running')).includes('plan-edge-flow'));
      assert.ok(!classes(edge('ordinary')).includes('plan-edge-flow'));
      assert.ok(!classes(edge('missing')).includes('plan-edge-flow'));
      for (const el of [...groups, ...paths]) {
        for (const name of ['plan-node-running', 'plan-node-pending', 'plan-edge-flow']) {
          assert.ok(classes(el).filter(c => c === name).length <= 1);
        }
      }
    };
    check();
    for (const t of [0, 50, 100, 50]) { scene.draw(t); check(); }

    const plainNodes = nodes.map(({running, pending, ...node}) => node);
    const plainHost = new Element('div', document);
    const plain = context.window.snodoPlan.render.create(plainHost,
      {width:500, height:100, nodes:plainNodes, edges}, timeline);
    for (const t of [0, 50, 100]) {
      plain.draw(t);
      for (const name of ['plan-node-running', 'plan-node-pending', 'plan-edge-flow']) {
        assert.equal(plainHost.querySelectorAll('.' + name).length, 0);
      }
    }
    """
    subprocess.run([NODE, "-e", harness, str(STATIC)], check=True, text=True)
