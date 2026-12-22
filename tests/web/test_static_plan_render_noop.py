"""Render hand-written plan layouts independently of the layout builder."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("with_noop", [False, True])
def test_noop_replay(with_noop):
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
    for (const name of ['plan-d3.js', 'plan-render.js'])
      vm.runInContext(fs.readFileSync(process.argv[1] + '/' + name, 'utf8'), context);
    const withNoop = process.argv[2] === 'true';
    const nodes = [{id:'w1', kind:'wave', wave:1, label:'Wave 1', x:100, y:100, w:80},
      {id:'w2', kind:'wave', wave:2, label:'Wave 2', x:400, y:100, w:80}];
    if (withNoop) nodes.splice(1, 0, {id:'noop', kind:'noop', wave:1, label:'No-Op', x:250, y:100, w:70});
    const edges = withNoop ? [{from:'w1', to:'noop'}, {from:'noop', to:'w2'}] : [{from:'w1', to:'w2'}];
    const timeline = {duration:4000, introEnd:1000, waves:[{id:1, start:1000}, {id:2, start:2200}], tasks:{}, rail:{}};
    const host = new Element('div', document);
    const scene = context.window.snodoPlan.render.create(host, {width:500, height:200, nodes, edges}, timeline);
    const group = id => host.querySelectorAll('g').find(g => g.__data__ && g.__data__.id === id);
    const paths = () => host.querySelectorAll('path').filter(p => p.__data__ && p.__data__.from);
    scene.draw(0);
    assert.equal(group('w1').attrs.opacity, '0');
    if (withNoop) assert.equal(group('noop').attrs.opacity, '0');
    scene.draw(750);
    if (withNoop) {
      assert.equal(group('noop').attrs.opacity, group('w1').attrs.opacity);
      assert.ok(Number(group('noop').attrs.opacity) > 0);
    }
    scene.draw(timeline.duration);
    assert.equal(group('w1').attrs.opacity, '1');
    assert.equal(group('w2').attrs.opacity, '1');
    assert.equal(group('w1').querySelector('rect').attrs['stroke-dasharray'], undefined);
    assert.ok(group('w1').querySelector('rect').attrs.stroke.includes('--plan-wave'));
    if (withNoop) {
      const noop = group('noop'), rect = noop.querySelector('rect');
      assert.equal(noop.attrs.opacity, '1');
      assert.equal(noop.querySelector('text').textContent, 'No-Op');
      assert.equal(rect.attrs['stroke-dasharray'], '5 4');
      assert.ok(rect.attrs.stroke.includes('--muted'));
    }
    const allPaths = paths();
    assert.equal(allPaths.length, edges.length * 2);
    for (const e of edges) {
      const pair = allPaths.filter(p => p.__data__ === e);
      assert.equal(pair.length, 2);
      for (const p of pair) { assert.ok(p.attrs.d); assert.equal(p.attrs.opacity, '0.7'); }
      const arrow = pair.find(p => p.attrs.class === 'arrow');
      const target = nodes.find(n => n.id === e.to);
      assert.ok(arrow.attrs.d.startsWith(`M${target.x - target.w / 2},${target.y}L`));
    }
    scene.destroy();
    """
    subprocess.run([NODE, "-e", harness, str(STATIC), str(with_noop).lower()], check=True, text=True)
