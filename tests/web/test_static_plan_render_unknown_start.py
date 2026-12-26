"""Unknown-start task and merge nodes stay visible with their wave."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
PACKAGE = ROOT / "packages/snodo-plan-view/src/plan-render.js"
STATIC = ROOT / "snodo/web/static"
NODE = shutil.which("node")


def test_package_and_dashboard_copies_are_identical():
    assert PACKAGE.read_bytes() == (STATIC / "plan-render.js").read_bytes()


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_unknown_start_falls_back_to_wave_appearance():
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
    const nodes = [
      {id:'w1', kind:'wave', wave:1, label:'Wave 1', x:100, y:100, w:80},
      {id:'lost', kind:'task', wave:1, taskId:'lost', label:'Lost task', x:300, y:100, w:120},
      {id:'lost-merge', kind:'merge', wave:1, taskId:'lost', label:'Lost merge', x:300, y:200},
      {id:'known', kind:'task', wave:1, taskId:'known', label:'Known task', x:500, y:100, w:120},
      {id:'w2', kind:'wave', wave:2, label:'Wave 2', x:100, y:300, w:80},
      {id:'wave-less', kind:'task', wave:2, taskId:'wave-less', label:'Wave-less start', x:300, y:300, w:120}
    ];
    const edges = [{from:'w1', to:'lost'}, {from:'w1', to:'known'}];
    const timeline = {duration:4000, introEnd:1000, waves:[{id:1, start:1000}],
      tasks:{known:{start:2200}}, rail:{}};
    const host = new Element('div', document);
    const scene = context.window.snodoPlan.render.create(host, {width:600, height:400, nodes, edges}, timeline);
    const group = id => host.querySelectorAll('g').find(g => g.__data__ && g.__data__.id === id);
    scene.draw(0);
    for (const id of ['w1', 'lost', 'lost-merge', 'known', 'w2', 'wave-less'])
      assert.equal(group(id).attrs.opacity, '0');
    scene.draw(750);
    const wave750 = Number(group('w1').attrs.opacity);
    assert.ok(wave750 > 0 && wave750 < 1);
    assert.equal(group('lost').attrs.opacity, group('w1').attrs.opacity);
    assert.equal(group('lost-merge').attrs.opacity, group('w1').attrs.opacity);
    assert.equal(group('known').attrs.opacity, '0');
    // A missing wave start uses the intro-relative wave fallback (450ms).
    assert.equal(group('w2').attrs.opacity, '1');
    assert.equal(group('wave-less').attrs.opacity, group('w2').attrs.opacity);
    scene.draw(1000);
    assert.equal(group('w1').attrs.opacity, '1');
    assert.equal(group('lost').attrs.opacity, '1');
    assert.equal(group('lost-merge').attrs.opacity, '1');
    assert.equal(group('known').attrs.opacity, '0');
    assert.equal(group('lost').querySelector('text').textContent, 'Lost task');
    assert.ok(group('lost').querySelector('rect').attrs.stroke.includes('--plan-task'));
    assert.ok(group('lost-merge').querySelector('rect').attrs.stroke.includes('--plan-merge'));
    scene.draw(2350);
    assert.ok(Math.abs(Number(group('known').attrs.opacity) - 0.5) < 1e-9);
    assert.equal(group('lost').attrs.opacity, '1');
    scene.draw(4000);
    for (const id of ['w1', 'lost', 'lost-merge', 'known', 'w2', 'wave-less'])
      assert.equal(group(id).attrs.opacity, '1');
    scene.destroy();
    """
    subprocess.run([NODE, "-e", harness, str(STATIC)], check=True, text=True)
