from pathlib import Path
import shutil
import subprocess


PLAN = Path(__file__).parents[2] / "snodo" / "web" / "static" / "plan.js"


def test_plan_links_polling_and_navigation() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the plan page"
    harness = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.parentNode = null; }
  append(...children) { for (const child of children) { child.parentNode = this; this.children.push(child); } }
  replaceChildren(...children) { this.children.forEach(c => c.parentNode = null); this.children = []; this.append(...children); }
  replaceWith(next) { const p = this.parentNode; const i = p.children.indexOf(this); p.children[i] = next; next.parentNode = p; this.parentNode = null; }
}
const document = {
  createElement: tag => new Element(tag),
  head: {append(script) { script.onload(); }},
};
const location = {hash: '#/plan?project=local&plan=first'};
let links = {upstream: [{project: 'remote & co', plan: 'other/plan'}], downstream: []};
let detail = {name: 'first'};
let calls = [], layouts = [], timelines = [], handlers = [];
const fetch = async url => {
  calls.push(url);
  if (url.startsWith('/api/plan/links?')) {
    if (links instanceof Error) throw links;
    if (links === 'http-error') return {ok: false};
    if (links === 'bad-json') return {ok: true, json: async () => { throw Error('bad json'); }};
    return {ok: true, json: async () => links};
  }
  assert.ok(url.startsWith('/api/plan?'));
  return {ok: true, json: async () => detail};
};
const window = {snodoPlan: {
  timeline: {build(d) { timelines.push(d); return {duration: 10}; }},
  layout: {build(d) { layouts.push(d); return {}; }},
  modal: {create: () => ({close() {}})},
  render: {create(host, layout, timeline, callbacks) { handlers.push(callbacks); return {destroy() {}, draw() {}, getView: () => undefined}; }},
  legend: {create: () => ({destroy() {}})},
  controls: {create: () => ({destroy() {}, setDuration() {}, getTime: () => 0})},
}};
vm.runInNewContext(process.argv[1], {window, document, location, fetch, URLSearchParams, Promise, Error, Array, JSON});
(async () => {
  const container = new Element('main');
  await window.snodoViews.plan(container);
  assert.equal(calls[0], '/api/plan/links?project=local&plan=first');
  assert.equal(calls[1], '/api/plan?project=local&plan=first');
  assert.deepEqual(layouts[0].links, links);
  assert.deepEqual(timelines[0].links, links);
  assert.equal(detail.links, undefined);
  handlers[0].onSelectPlan('other/plan', 'remote & co');
  assert.equal(location.hash, '/plan?project=remote+%26+co&plan=other%2Fplan');
  location.hash = '#/plan?project=local&plan=first';
  await window.snodoViews.plan(container);
  assert.equal(layouts.length, 1, 'unchanged poll should not redraw');
  links = {upstream: [], downstream: [{project: 'another', plan: 'next'}]};
  await window.snodoViews.plan(container);
  assert.equal(layouts.length, 2, 'changed links should redraw');
  assert.deepEqual(layouts[1].links, links);
  handlers[1].onSelectPlan('next', 'another');
  assert.equal(location.hash, '/plan?project=another&plan=next');
  handlers[1].onSelectPlan('local plan');
  assert.equal(location.hash, '/plan?project=local&plan=local+plan');
  location.hash = '#/plan?project=local&plan=first';
  for (const failure of [new Error('offline'), 'http-error', 'bad-json', null,
    {error: 'unavailable', upstream: [], downstream: []}, {upstream: [], downstream: {}}]) {
    links = failure;
    await window.snodoViews.plan(container);
    assert.equal(layouts.at(-1).links, undefined);
    assert.equal(container.children[0].className, 'plan-view');
  }
  assert.equal(layouts.length, 3, 'repeated failures should not redraw');
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    subprocess.run([node, "-e", harness, PLAN.read_text(encoding="utf-8")], check=True)


def test_plan_graph_address_changes_the_chosen_project_and_person_choice_opens_plans() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the plan page"
    harness = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.parentNode = null; }
  append(...children) { for (const child of children) { child.parentNode = this; this.children.push(child); } }
  replaceChildren(...children) { this.children.forEach(c => c.parentNode = null); this.children = []; this.append(...children); }
  replaceWith(next) { const p = this.parentNode; const i = p.children.indexOf(this); p.children[i] = next; next.parentNode = p; this.parentNode = null; }
  remove() { if (!this.parentNode) return; this.parentNode.children = this.parentNode.children.filter(child => child !== this); this.parentNode = null; }
}
const document = {
  createElement: tag => new Element(tag),
  head: {append(script) { script.onload(); }},
};
const location = {hash: '#/plan?project=alpha&plan=first'};
const projects = ['alpha', 'beta'];
let selected = 'alpha';
const listeners = [];
const choice = {
  chosen: () => selected,
  choose(value) {
    if (!projects.includes(value) || value === selected) return;
    selected = value;
    listeners.slice().forEach((fn) => fn(selected));
  },
  onChange(fn) { listeners.push(fn); },
};
let calls = [];
let destroyed = 0;
const fetch = async url => {
  calls.push(String(url));
  if (url.startsWith('/api/plan/links?')) return {ok: true, json: async () => ({upstream: [], downstream: []})};
  assert.ok(url.startsWith('/api/plan?'));
  return {ok: true, json: async () => ({name: 'first'})};
};
const window = {snodoProject: choice, snodoPlan: {
  timeline: {build() { return {duration: 10}; }},
  layout: {build() { return {}; }},
  modal: {create: () => ({close() {}})},
  render: {create() { return {destroy() { destroyed += 1; }, draw() {}, getView: () => undefined}; }},
  legend: {create: () => ({destroy() {}})},
  controls: {create: () => ({destroy() {}, setDuration() {}, getTime: () => 0})},
}};
vm.runInNewContext(process.argv[1], {window, document, location, fetch, URLSearchParams, Promise, Error, Array, JSON});
(async () => {
  const container = new Element('main');
  await window.snodoViews.plan(container);
  assert.equal(choice.chosen(), 'alpha');
  assert.equal(location.hash, '#/plan?project=alpha&plan=first');

  location.hash = '#/plan?project=beta&plan=second';
  calls = [];
  await window.snodoViews.plan(container);
  assert.equal(choice.chosen(), 'beta');
  assert.equal(location.hash, '#/plan?project=beta&plan=second');
  assert.ok(calls.includes('/api/plan/links?project=beta&plan=second'));
  assert.ok(calls.includes('/api/plan?project=beta&plan=second'));

  location.hash = '#/plan?project=nowhere&plan=third';
  calls = [];
  await window.snodoViews.plan(container);
  assert.equal(choice.chosen(), 'beta');
  assert.ok(calls.includes('/api/plan?project=nowhere&plan=third'));

  location.hash = '#/plan?project=beta&plan=second';
  calls = [];
  const before = destroyed;
  await window.snodoViews.plan(container);
  choice.choose('alpha');
  await Promise.resolve();
  assert.equal(choice.chosen(), 'alpha');
  assert.equal(location.hash, '#/plans');
  assert.ok(destroyed > before);
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    subprocess.run([node, "-e", harness, PLAN.read_text(encoding="utf-8")], check=True)
