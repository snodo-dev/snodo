"""Integration coverage for the optional, static plan timeline strip."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("module,timing", [(True, True), (True, False), (False, True), (False, False)])
def test_optional_strip(module, timing):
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
      querySelectorAll(selector) { const [tag, cls] = selector.split('.'); let result = [];
        for (const child of this.children) { if ((!tag || child.tag === tag) && (!cls || (child.attrs.class || '').split(' ').includes(cls))) result.push(child);
          result = result.concat(child.querySelectorAll(selector)); } return result; }
      querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    }
    const document = {createElementNS(ns, tag) { return new Element(tag, document); },
      createElement(tag) { return new Element(tag, document); }};
    document.documentElement = new Element('html', document);
    const context = {window: {}, document, console}; vm.createContext(context);
    const load = name => vm.runInContext(fs.readFileSync(process.argv[1] + '/' + name, 'utf8'), context);
    load('plan-d3.js'); load('plan-duration.js');
    const hasModule = process.argv[2] === 'true', hasTiming = process.argv[3] === 'true';
    if (hasModule) load('plan-strip.js');
    load('plan-render.js');
    const layout = {width: 500, height: 300, strip: {x1: 20, x2: 480, y: 240},
      nodes: [{id: 'main', kind: 'main', x: 50, y: 180, label: 'main'}], edges: []};
    const timeline = {duration: 1000, tasks: {}, waves: []};
    if (hasTiming) timeline.timing = {start: 100, end: 200, waves: []};
    let calls = 0;
    if (hasModule) {
      const draw = context.window.snodoPlan.strip.draw;
      context.window.snodoPlan.strip.draw = (svg, actualLayout, actualTiming) => {
        calls++; assert.strictEqual(actualLayout, layout); assert.strictEqual(actualTiming, timeline.timing);
        return draw(svg, actualLayout, actualTiming);
      };
    }
    const host = new Element('div', document);
    const scene = context.window.snodoPlan.render.create(host, layout, timeline);
    const svg = host.querySelector('svg');
    const expected = hasModule && hasTiming;
    assert.equal(calls, expected ? 1 : 0);
    assert.equal(svg.querySelectorAll('g.plan-strip').length, expected ? 1 : 0);
    const strip = svg.querySelector('g.plan-strip');
    if (strip) assert.strictEqual(strip.parentNode, svg);
    scene.draw(0); scene.draw(timeline.duration); scene.draw(0);
    assert.equal(calls, expected ? 1 : 0);
    assert.equal(svg.querySelectorAll('g.plan-strip').length, expected ? 1 : 0);
    if (strip) assert.strictEqual(svg.querySelector('g.plan-strip'), strip);
    scene.destroy(); assert.equal(host.children.length, 0);
    """
    subprocess.run([NODE, "-e", harness, str(STATIC), str(module).lower(), str(timing).lower()],
                   check=True, text=True)
