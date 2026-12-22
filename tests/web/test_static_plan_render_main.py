"""Check the main timeline and delivery edge geometry in the standalone renderer."""
import subprocess

import pytest

from tests.web.test_static_plan_render import NODE, STATIC


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("main_x", [120, 240, 60])
def test_main_delivery_geometry(main_x):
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
    const mainX = Number(process.argv[2]);
    const layout = {width: 400, height: 400, nodes: [
      {id: 'integration', kind: 'integration', label: 'Integration', x: 120, y: 100},
      {id: 'main', kind: 'main', label: 'main', x: mainX, y: 300}
    ], edges: [{from: 'integration', to: 'main'}]};
    const timeline = {duration: 1000, state: 'done', rail: {at: 100}};
    const host = new Element('div', document);
    const scene = context.window.snodoPlan.render.create(host, layout, timeline);
    scene.draw(timeline.duration);
    const line = host.querySelector('line');
    assert.deepStrictEqual([line.attrs.x1, line.attrs.x2, line.attrs.y1, line.attrs.y2],
      [String(mainX), '380', '300', '300']);
    const paths = host.querySelectorAll('path');
    const edge = paths.find(p => p.__data__ && p.__data__.from === 'integration' && p.attrs.class !== 'arrow');
    const arrow = paths.find(p => p.attrs.class === 'arrow');
    const expected = mainX === 120 ? 'M120,117V285' : `M120,117V201H${mainX}V285`;
    assert.equal(edge.attrs.d, expected);
    assert.equal(arrow.attrs.d, `M${mainX},285L${mainX + 3},278L${mainX - 3},278Z`);
    scene.destroy();
    """
    subprocess.run([NODE, "-e", harness, str(STATIC), str(main_x)], check=True, text=True)
