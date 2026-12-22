"""Exercise the standalone plan renderer with the bundled D3 selection."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


def test_safe_standalone_script():
    source = (STATIC / "plan-render.js").read_text()
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "http://", "https://"):
        assert forbidden not in source
    assert ".text(" in source or "textContent" in source
    assert "window.snodoPlan.render = { create }" in source
    for name in ("intent", "plan", "wave", "task", "coder", "validator", "merge",
                 "integration", "main", "pass", "warn", "fail"):
        assert f"var(--plan-{name}," in source
    for category in ("security", "architecture", "quality", "acceptance", "other"):
        assert f"var(--plan-validator-{category}," in source


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("explicit_width", [False, True])
@pytest.mark.parametrize("detail", [
    {},
    {"name": "chosen", "siblings": {"siblings": [{"name": "other"}]},
     "waves": [{"id": 1, "tasks": ["a"]}],
     "tasks": {"a": {"status": "done", "runs": [{"started_at": 1, "completed_at": 4}]}},
     "events": [{"type": "dispatch", "task": "a", "coder": "c", "t": 1},
                {"type": "validate", "task": "a", "validators": ["v"], "t": 3},
                {"type": "task_merged", "task": "a", "t": 4}]},
])
def test_render_at_start_and_end(detail, explicit_width):
    harness = r"""
    const fs = require('fs'), vm = require('vm'), assert = require('assert');
    class Element {
      constructor(tag, doc) { this.tag = tag; this.ownerDocument = doc; this.namespaceURI = 'svg';
        this.children = []; this.attrs = {}; this.style = {setProperty(k,v){this[k]=v;}, removeProperty(k){delete this[k];}};
        this.listeners = {}; this.parentNode = null; }
      insertBefore(el, next) { if (el.parentNode) el.parentNode.removeChild(el);
        const i = this.children.indexOf(next); this.children.splice(i < 0 ? this.children.length : i, 0, el);
        el.parentNode = this; return el; }
      appendChild(el) { return this.insertBefore(el, null); }
      removeChild(el) { this.children.splice(this.children.indexOf(el), 1); el.parentNode = null; }
      setAttribute(k,v) { this.attrs[k] = String(v); }
      removeAttribute(k) { delete this.attrs[k]; }
      addEventListener(k, fn) { this.listeners[k] = fn; }
      removeEventListener(k) { delete this.listeners[k]; }
      compareDocumentPosition(other) { return this.parentNode.children.indexOf(this) < this.parentNode.children.indexOf(other) ? 4 : 2; }
      querySelectorAll(selector) { const [tag, cls] = selector.split('.'); let result = [];
        for (const child of this.children) { if ((!tag || child.tag === tag) && (!cls || (child.attrs.class || '').split(' ').includes(cls))) result.push(child);
          result = result.concat(child.querySelectorAll(selector)); } return result; }
      querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    }
    const document = {createElementNS(ns, tag) { return new Element(tag, document); },
      createElement(tag) { return new Element(tag, document); }};
    document.documentElement = new Element('html', document);
    const context = {window: {}, document, console}; vm.createContext(context);
    for (const name of ['plan-d3.js', 'plan-duration.js', 'plan-layout.js', 'plan-timeline.js', 'plan-strip.js', 'plan-render.js'])
      vm.runInContext(fs.readFileSync(process.argv[1] + '/' + name, 'utf8'), context);
    const detail = JSON.parse(process.argv[2]);
    const layout = context.window.snodoPlan.layout.build(detail);
    const timeline = context.window.snodoPlan.timeline.build(detail);
    for (const task of Object.values(timeline.tasks)) {
      if (task.agents.length) task.agents[0].outcome = "unknown-outcome";
    }
    for (const [i, category] of ['security', 'architecture', 'quality', 'acceptance', 'unknown', null, undefined].entries()) {
      const n = {id: 'test-validator-' + i, kind: 'agent', role: 'validator', label: 'validator-' + i,
        taskId: 'test-task', x: 10, y: 10, stage: {kind: 'agent', ref: 'test-task', agent: 'validator-' + i}};
      if (category !== undefined) n.category = category;
      layout.nodes.push(n);
    }
    timeline.tasks['test-task'] = {agents: layout.nodes.filter(n => n.taskId === 'test-task')
      .map(n => ({name: n.label, role: 'validator', start: 0, end: timeline.duration, outcome: 'unknown-outcome'}))};
    if (process.argv[3] === 'true') {
      for (const n of layout.nodes.filter(n => !['agent', 'merge', 'main'].includes(n.kind))) {
        n.w = 154; n.title = 'Full ' + n.label;
      }
    }
    const host = new Element('div', document); let selected, selectedStage;
    const scene = context.window.snodoPlan.render.create(host, layout, timeline,
      {onSelectPlan: n => selected = n, onSelectStage: stage => selectedStage = stage});
    scene.draw(0); assert.equal(host.querySelector('p').textContent, 'Intent');
    scene.draw(timeline.duration / 2);
    const agentGroup = host.querySelectorAll('g').find(g => g.__data__ && g.__data__.kind === 'agent');
    if (agentGroup) {
      const n = agentGroup.__data__, agent = timeline.tasks[n.taskId].agents.find(a => a.name === n.label && a.role === n.role);
      scene.draw(agent.start);
      assert.equal(agentGroup.querySelector('path.progress').attrs.d, '');
      scene.draw((agent.start + agent.end) / 2);
      if (agent.end > agent.start) assert.ok(agentGroup.querySelector('path.progress').attrs.d.includes('A11,11'));
      scene.draw(agent.end);
      assert.ok(agentGroup.querySelector('path.progress').attrs.d.includes('A11,11 0 1,1'));
      assert.ok(agentGroup.querySelector('circle.agent-body').attrs.stroke.includes('--plan-' + n.role));
      agent.outcome = 'pass'; scene.draw(agent.end);
      assert.ok(agentGroup.querySelector('circle.agent-body').attrs.stroke.includes('--plan-pass'));
      agent.outcome = 'warn'; scene.draw(agent.end);
      assert.ok(agentGroup.querySelector('circle.agent-body').attrs.stroke.includes('--plan-warn'));
      agent.outcome = 'fail'; scene.draw(agent.end);
      assert.ok(agentGroup.querySelector('circle.agent-body').attrs.stroke.includes('--plan-fail'));
      if (n.taskId === 'test-task') agent.outcome = 'unknown-outcome';
    }
    scene.draw(timeline.duration);
    assert.equal(host.querySelector('svg').style['min-width'], (layout.width * 0.75) + 'px');
    const main = layout.nodes.find(n => n.kind === 'main');
    if (main) {
      const line = host.querySelector('line');
      assert.equal(Number(line.attrs.x1), main.x);
      assert.equal(Number(line.attrs.x2), layout.width - 20);
      assert.equal(Number(line.attrs.y1), main.y);
      assert.equal(Number(line.attrs.y2), main.y);
    }
    for (const group of host.querySelectorAll('g').filter(g => g.__data__ && g.attrs.class && g.attrs.class.startsWith('plan-node '))) {
      const n = group.__data__;
      if (n.kind === 'agent') {
        assert.ok(group.attrs.transform.startsWith(`translate(${n.x},${n.y}) `));
      } else if (!['merge', 'main'].includes(n.kind)) {
        const width = n.w == null ? Math.max(90, Math.min(210, n.label.length * 6.2 + 24)) : n.w;
        const rect = group.querySelector('rect');
        assert.equal(Number(rect.attrs.width), width);
        assert.equal(Number(rect.attrs.x), -width / 2);
        assert.equal(group.querySelector('text').textContent, n.label);
        if (n.title != null) assert.equal(group.querySelector('title').textContent, n.title);
      }
    }
    if (timeline.rail && timeline.state === 'done') { assert.equal(host.querySelector('p').textContent, 'Delivered');
      assert.equal(host.querySelector('text.check').textContent, '✓'); }
    for (const group of host.querySelectorAll('g').filter(g => g.__data__ && g.__data__.stage)) {
      const n = group.__data__;
      assert.equal(group.attrs.tabindex, '0'); assert.equal(group.attrs.role, 'button');
      assert.equal(group.attrs['aria-label'], 'Show what happened in ' + n.label);
      assert.equal(group.style.cursor, 'pointer');
      selectedStage = null; group.listeners.click.call(group, {}); assert.strictEqual(selectedStage, n.stage);
      for (const key of ['Enter', ' ']) {
        let prevented = false; selectedStage = null;
        group.listeners.keydown.call(group, {key, preventDefault(){ prevented = true; }});
        assert.ok(prevented); assert.strictEqual(selectedStage, n.stage);
      }
      selectedStage = null; group.listeners.keydown.call(group, {key: 'Escape'}); assert.equal(selectedStage, null);
      if (n.id.startsWith('test-validator-')) {
        const category = ['security', 'architecture', 'quality', 'acceptance'].includes(n.category) ? n.category : 'other';
        const color = '--plan-validator-' + category;
        assert.ok(group.querySelector('path.progress').attrs.fill.includes(color));
        assert.ok(group.querySelectorAll('text')[1].attrs.fill.includes(color));
        scene.draw(0); assert.ok(group.querySelector('circle.agent-body').attrs.stroke.includes(color));
        const agent = timeline.tasks[n.taskId].agents.find(a => a.name === n.label);
        scene.draw(timeline.duration); assert.ok(group.querySelector('circle.agent-body').attrs.stroke.includes(color));
        agent.outcome = 'pass'; scene.draw(timeline.duration);
        assert.ok(group.querySelector('circle.agent-body').attrs.stroke.includes('--plan-pass'));
      }
    }
    const sibling = host.querySelectorAll('g').find(n => n.__data__ && n.__data__.clickable);
    if (sibling) { sibling.listeners.click.call(sibling, {}); assert.equal(selected, 'other');
      sibling.listeners.keydown.call(sibling, {key:' ', preventDefault(){}}); assert.equal(selected, 'other'); }
    scene.draw(0); assert.equal(host.querySelector('p').textContent, 'Intent');
    scene.destroy(); assert.equal(host.children.length, 0);
    """
    subprocess.run([NODE, "-e", harness, str(STATIC), json.dumps(detail), json.dumps(explicit_width)],
                   check=True, text=True)
