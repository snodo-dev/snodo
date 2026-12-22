"""Exercise live plan markers and view state with the standalone renderer."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_live_render_and_view():
    # Reuse the small DOM stub used by the standalone renderer tests.
    source = Path(__file__).with_name("test_static_plan_render.py").read_text()
    stub = source.split('    harness = r"""', 1)[1].split('    const detail =', 1)[0]
    harness = stub + r"""
    const nodes = [
      {id:'main', kind:'main', label:'Main', x:500, y:50},
      {id:'a', kind:'task', taskId:'a', label:'a', x:50, y:50},
      {id:'b', kind:'task', taskId:'b', label:'b', x:100, y:50},
      {id:'c', kind:'task', taskId:'c', label:'c', x:150, y:50},
      {id:'coder', kind:'agent', taskId:'a', role:'coder', label:'Alice', x:200, y:50},
      {id:'validator', kind:'agent', taskId:'b', role:'validator', label:'Review', x:250, y:50}
    ];
    const layout = {width:600, height:300, nodes, edges:[]};
    const timeline = {duration:100, introEnd:10, state:'running', rail:{at:50}, waves:[],
      tasks:{a:{start:0, agents:[{name:'Alice', role:'coder', start:0}]},
             b:{start:0, agents:[{name:'Review', role:'validator', start:0}]},
             c:{start:0, agents:[]}},
      live:{running:true, active:[{task:'a', role:'coder', name:'Alice'},
        {task:'b', role:'validator', name:'Review'}, {task:'c', role:'coder', name:'New'}]}};
    const host = new Element('div', document), view = {x:10, y:20, w:300, h:150};
    const scene = context.window.snodoPlan.render.create(host, layout, timeline, {view});
    assert.deepEqual({...scene.getView()}, view);
    assert.equal(host.querySelector('svg').attrs.viewBox, '10 20 300 150');
    view.x = 99; const snapshot = scene.getView(); snapshot.y = 99;
    assert.equal(scene.getView().x, 10); assert.equal(scene.getView().y, 20);
    scene.draw(100);
    assert.equal(host.querySelector('text.check').textContent, '');
    assert.equal(host.querySelector('p').textContent, 'Running');
    const groups = host.querySelectorAll('g').filter(g => g.attrs.class && g.attrs.class.startsWith('plan-node '));
    for (const id of ['coder', 'validator', 'c']) {
      const group = groups.find(g => g.__data__.id === id);
      assert.equal(group.querySelectorAll('g.plan-live-dot').length, 1);
      assert.equal(group.querySelectorAll('g.plan-live-dot')[0].querySelectorAll('circle').length, 1);
    }
    assert.equal(host.querySelectorAll('g.plan-live-dot').length, 3);
    scene.draw(100); assert.equal(host.querySelectorAll('g.plan-live-dot').length, 3);
    timeline.live.running = false; timeline.state = 'done'; scene.draw(100);
    assert.equal(host.querySelectorAll('g.plan-live-dot').length, 0);
    assert.equal(host.querySelector('text.check').textContent, '✓');
    assert.equal(host.querySelector('p').textContent, 'Delivered');
    scene.draw(49); assert.equal(host.querySelector('text.check').textContent, '');
    host.querySelector('svg').listeners.dblclick();
    assert.deepEqual({...scene.getView()}, {x:0, y:0, w:600, h:300});
    scene.destroy();
    """
    subprocess.run([NODE, "-e", harness, str(STATIC)], check=True, text=True)
