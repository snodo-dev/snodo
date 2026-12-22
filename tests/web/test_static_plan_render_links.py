"""Exercise cross-project links in the standalone plan renderer."""
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
@pytest.mark.parametrize("with_links", [False, True])
def test_link_lane(with_links):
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
    for (const name of ['plan-d3.js', 'plan-layout.js', 'plan-timeline.js', 'plan-render.js'])
      vm.runInContext(fs.readFileSync(process.argv[1] + '/' + name, 'utf8'), context);

    const withLinks = process.argv[2] === 'true';
    const detail = {name: 'chosen', siblings: {siblings: [{name: 'other'}]}};
    if (withLinks) detail.links = {
      upstream: [{message_id: 'incoming', linked_plan: {project: 'alpha', plan: 'first'}}],
      downstream: [{message_id: 'outgoing', plans: [{project: 'beta', plan: 'second'}]}]
    };
    const layout = context.window.snodoPlan.layout.build(detail);
    const timeline = context.window.snodoPlan.timeline.build(detail);
    const host = new Element('div', document), calls = [];
    const scene = context.window.snodoPlan.render.create(host, layout, timeline,
      {onSelectPlan: (...args) => calls.push(args)});
    const groups = host.querySelectorAll('g').filter(g => g.__data__ && g.__data__.kind === 'link');
    assert.equal(groups.length, withLinks ? 4 : 0);
    for (const t of [0, timeline.duration]) {
      scene.draw(t);
      for (const g of groups) {
        const n = g.__data__, rect = g.querySelector('rect');
        assert.equal(g.attrs.opacity, '1');
        assert.ok(g.attrs.transform.endsWith('scale(1)'));
        assert.ok(rect.attrs.stroke.includes('--plan-link-' + n.role));
        assert.equal(g.querySelector('text').textContent, n.label);
        if (n.role === 'message') {
          assert.equal(g.attrs.role, undefined); assert.equal(g.listeners.click, undefined);
        } else {
          assert.equal(g.attrs.role, 'button'); assert.equal(g.attrs.tabindex, '0');
          assert.equal(g.style.cursor, 'pointer');
          assert.equal(n.label, n.project + ' / ' + n.plan);
        }
      }
      const paths = host.querySelectorAll('path').filter(p => p.__data__ && p.__data__.kind === 'link');
      assert.equal(paths.length, withLinks ? 8 : 0);
      for (const p of paths) {
        const target = layout.nodes.find(n => n.id === p.__data__.to);
        const color = target.kind === 'link' ? '--plan-link-' + target.role : '--plan-' + target.kind;
        assert.ok((p.attrs.class === 'arrow' ? p.attrs.fill : p.attrs.stroke).includes(color));
        assert.ok(p.attrs.d); assert.ok(Number(p.attrs.opacity) > 0);
        if (p.attrs.class !== 'arrow') assert.ok(p.attrs['stroke-dasharray']);
      }
    }
    for (const g of groups.filter(g => g.__data__.role === 'plan')) {
      const n = g.__data__;
      g.listeners.click.call(g, {});
      for (const key of ['Enter', ' ']) {
        let prevented = false;
        g.listeners.keydown.call(g, {key, preventDefault(){ prevented = true; }});
        assert.ok(prevented);
      }
      assert.deepEqual(calls.splice(0), Array(3).fill([n.plan, n.project]));
      g.listeners.keydown.call(g, {key: 'Escape'}); assert.equal(calls.length, 0);
    }
    const sibling = host.querySelectorAll('g').find(g => g.__data__ && g.__data__.clickable);
    sibling.listeners.click.call(sibling, {});
    assert.deepEqual(calls.pop(), ['other']);
    scene.destroy(); assert.equal(host.children.length, 0);
    """
    subprocess.run([NODE, "-e", harness, str(STATIC), str(with_links).lower()],
                   check=True, text=True)
