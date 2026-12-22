"""Exercise chip nodes independently of the plan layout producer."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_chip_rendering_and_interaction():
    source = Path(__file__).with_name("test_static_plan_render.py").read_text()
    stub = source.split('    harness = r"""', 1)[1].split('    const detail =', 1)[0]
    stub = stub.replace(
        "['plan-d3.js', 'plan-duration.js', 'plan-layout.js', 'plan-timeline.js', 'plan-strip.js', 'plan-render.js']",
        "['plan-d3.js', 'plan-render.js']",
    )
    harness = stub + r"""
    const timeline = {duration:1000, introEnd:10, tasks:{}, waves:[{id:1, start:0}]};
    const wave = {id:'wave', kind:'wave', wave:1, x:40, y:40, label:'Wave 1'};
    const chip = {id:'a', kind:'chip', taskId:'a', x:200, y:100, w:210,
      label:'1.1_model-timestamps · 7m 2s · ×2 <safe>'};
    const other = {id:'b', kind:'chip', x:200, y:150, w:180, label:'Finished'};
    let selected;
    const host = new Element('div', document);
    const scene = context.window.snodoPlan.render.create(host,
      {width:400, height:250, nodes:[wave, chip, other], edges:[{from:'wave', to:'a'}]},
      timeline, {onSelectStage: stage => selected = stage});
    scene.draw(1000);
    const chips = host.querySelectorAll('g.plan-chip');
    assert.equal(chips.length, 2);
    const group = host.querySelectorAll('g.plan-node-chip').find(g => g.__data__ === chip);
    assert.equal(group.querySelectorAll('g.plan-chip').length, 1);
    assert.deepEqual(group.querySelectorAll('text').map(t => t.textContent), ['✓', chip.label]);
    assert.equal(group.querySelector('rect').attrs.width, '210');
    assert.equal(group.querySelector('rect').attrs.x, '-105');
    assert.ok(Number(group.querySelector('rect').attrs.rx) > 0);
    assert.equal(group.attrs.transform, 'translate(200,100) scale(1)');
    assert.equal(group.attrs.opacity, '1');
    const paths = host.querySelectorAll('path');
    assert.equal(paths.length, 2);
    assert.equal(paths[0].attrs.d, 'M40,57V100H95');
    assert.ok(paths[1].attrs.d.startsWith('M95,100L'));
    assert.equal(group.attrs.role, 'button');
    group.listeners.click.call(group, {});
    assert.equal(selected.kind, 'task'); assert.equal(selected.ref, 'a');
    for (const key of ['Enter', ' ']) {
      selected = null; let prevented = false;
      group.listeners.keydown.call(group, {key, preventDefault(){ prevented = true; }});
      assert.ok(prevented); assert.equal(selected.ref, 'a');
    }
    const noninteractive = host.querySelectorAll('g.plan-node-chip').find(g => g.__data__ === other);
    assert.equal(noninteractive.listeners.click, undefined);
    scene.destroy();

    // A scene without chips retains the existing task box, stage and edge geometry.
    const stage = {kind:'task', ref:'a'};
    const task = {id:'task', kind:'task', taskId:'a', label:'Task', x:200, y:100, w:120, stage};
    const plain = new Element('div', document);
    const plainScene = context.window.snodoPlan.render.create(plain,
      {width:400, height:250, nodes:[wave, task], edges:[{from:'wave', to:'task'}]},
      {...timeline, tasks:{a:{start:0}}}, {onSelectStage: s => selected = s});
    plainScene.draw(1000);
    assert.equal(plain.querySelectorAll('g.plan-chip').length, 0);
    const taskGroup = plain.querySelector('g.plan-node-task');
    assert.equal(taskGroup.querySelector('rect').attrs.width, '120');
    assert.equal(taskGroup.querySelector('rect').attrs.height, '34');
    assert.equal(taskGroup.querySelector('text').textContent, 'Task');
    assert.equal(plain.querySelectorAll('path')[0].attrs.d, 'M40,57V100H140');
    taskGroup.listeners.click.call(taskGroup, {}); assert.strictEqual(selected, stage);
    plainScene.destroy();
    """
    subprocess.run([NODE, "-e", harness, str(STATIC)], check=True, text=True)
