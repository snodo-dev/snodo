"""Exercise recon node rendering independently of the plan layout producer."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_recon_rendering_playback_and_fallback():
    source = Path(__file__).with_name("test_static_plan_render.py").read_text()
    stub = source.split('    harness = r"""', 1)[1].split('    const detail =', 1)[0]
    stub = stub.replace(
        "['plan-d3.js', 'plan-duration.js', 'plan-layout.js', 'plan-timeline.js', 'plan-strip.js', 'plan-render.js']",
        "['plan-d3.js', 'plan-render.js']",
    )
    harness = stub + r"""
    const timeline = {duration:1000, introEnd:400, tasks:{}, waves:[]};
    const complete = {id:'r1', kind:'recon', recon_id:'rec-1', status:'complete',
      started_at:100, completed_at:200, failed_agents:0, title:'Research existing API', x:60, y:40};
    const failed = {id:'r2', kind:'recon', recon_id:'rec-2', status:'failed',
      started_at:100, completed_at:200, failed_agents:2, title:'Investigate flaky test', x:100, y:40};
    const running = {id:'r3', kind:'recon', recon_id:'rec-3', status:'running',
      started_at:100, title:'Survey config', x:140, y:40};
    const intent = {id:'intent', kind:'intent', label:'Intent', x:20, y:40, w:90};
    const host = new Element('div', document);
    const scene = context.window.snodoPlan.render.create(host,
      {width:400, height:200, nodes:[intent, complete, failed, running], edges:[]}, timeline);
    scene.draw(150);

    const recons = host.querySelectorAll('g.plan-node-recon');
    assert.equal(recons.length, 3);
    const byId = id => recons.find(g => g.__data__.id === id);
    const completeGroup = byId('r1'), failedGroup = byId('r2'), runningGroup = byId('r3');
    for (const [group, node] of [[completeGroup, complete], [failedGroup, failed], [runningGroup, running]]) {
      const rect = group.querySelector('rect');
      assert.equal(rect.attrs.width, '20');
      assert.equal(rect.attrs.height, '20');
      assert.ok(Number(rect.attrs.rx) > 0);
      assert.equal(group.querySelector('text').textContent, 'R');
      assert.equal(group.querySelector('title').textContent, node.title);
      assert.equal(group.listeners.click, undefined);
      assert.equal(group.listeners.keydown, undefined);
      assert.equal(group.attrs.tabindex, undefined);
      assert.equal(group.attrs.role, undefined);
      assert.equal(group.__data__.stage, undefined);
    }

    const completeRect = completeGroup.querySelector('rect');
    const failedRect = failedGroup.querySelector('rect');
    const runningRect = runningGroup.querySelector('rect');
    assert.ok(completeRect.attrs.stroke.includes('--plan-merge'));
    assert.ok(failedRect.attrs.stroke.includes('--plan-fail'));
    assert.equal(completeRect.attrs['stroke-dasharray'], undefined);
    assert.equal(failedRect.attrs['stroke-dasharray'], undefined);
    assert.equal(runningRect.attrs['stroke-dasharray'], '5 4');
    assert.equal(runningRect.attrs.stroke.includes('--plan-fail'), false);

    // Recon marks share the intent's start offset of 0.
    const intentGroup = host.querySelectorAll('g.plan-node-intent')[0];
    for (const group of recons) {
      assert.equal(group.attrs.opacity, intentGroup.attrs.opacity);
      assert.ok(Number(group.attrs.opacity) > 0);
      assert.ok(group.attrs.transform.startsWith(`translate(${group.__data__.x},${group.__data__.y}) scale(`));
    }
    scene.draw(0);
    for (const group of recons) assert.equal(group.attrs.opacity, '0');
    scene.draw(300);
    for (const group of recons) assert.equal(group.attrs.opacity, '1');
    scene.destroy();

    // A recon node with missing optional completed_at and failed_agents still draws.
    const minimal = {id:'r4', kind:'recon', recon_id:'rec-4', status:'complete',
      title:'Minimal recon', x:80, y:80};
    const minimalHost = new Element('div', document);
    const minimalScene = context.window.snodoPlan.render.create(minimalHost,
      {width:200, height:160, nodes:[minimal], edges:[]}, timeline);
    minimalScene.draw(300);
    const minimalGroup = minimalHost.querySelector('g.plan-node-recon');
    assert.ok(minimalGroup);
    assert.equal(minimalGroup.querySelector('text').textContent, 'R');
    assert.equal(minimalGroup.querySelector('title').textContent, 'Minimal recon');
    assert.ok(minimalGroup.querySelector('rect').attrs.stroke.includes('--plan-merge'));
    minimalScene.destroy();

    // A graph without recon nodes keeps the existing markup for other kinds.
    const wave = {id:'w1', kind:'wave', wave:1, label:'Wave 1', x:40, y:40, w:80};
    const task = {id:'t1', kind:'task', taskId:'t1', label:'Task', x:200, y:100, w:120};
    const plainHost = new Element('div', document);
    const plainScene = context.window.snodoPlan.render.create(plainHost,
      {width:400, height:250, nodes:[wave, task], edges:[{from:'w1', to:'t1'}]},
      {...timeline, tasks:{t1:{start:0}}});
    plainScene.draw(1000);
    assert.equal(plainHost.querySelectorAll('g.plan-node-recon').length, 0);
    assert.equal(plainHost.querySelectorAll('text').some(t => t.textContent === 'R'), false);
    const taskGroup = plainHost.querySelector('g.plan-node-task');
    assert.equal(taskGroup.querySelector('rect').attrs.width, '120');
    assert.equal(taskGroup.querySelector('rect').attrs.height, '34');
    assert.equal(taskGroup.querySelector('text').textContent, 'Task');
    assert.equal(plainHost.querySelectorAll('path')[0].attrs.d, 'M40,57V100H140');
    plainScene.destroy();
    """
    subprocess.run([NODE, "-e", harness, str(STATIC)], check=True, text=True)


def test_static_render_copy_matches_package_source():
    package_copy = Path(__file__).parents[2] / "packages/snodo-plan-view/src/plan-render.js"
    assert (STATIC / "plan-render.js").read_bytes() == package_copy.read_bytes()
