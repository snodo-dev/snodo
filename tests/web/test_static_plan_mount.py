import subprocess
from pathlib import Path


def test_mount_refresh_and_destroy() -> None:
    script = Path(__file__).parents[2] / "snodo/web/static/plan.js"
    js = r'''
const assert = require('assert');
const fs = require('fs');
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.parentNode = null; }
  append(...nodes) { nodes.forEach(n => { n.parentNode = this; this.children.push(n); }); }
  replaceChildren(...nodes) { this.children.forEach(n => n.parentNode = null); this.children = []; this.append(...nodes); }
  replaceWith(node) { const p = this.parentNode; p.children[p.children.indexOf(this)] = node; node.parentNode = p; this.parentNode = null; }
  remove() { if (this.parentNode) { const p = this.parentNode; p.children.splice(p.children.indexOf(this), 1); this.parentNode = null; } }
}
global.document = {createElement: tag => new Node(tag), head: {append: s => s.onload()}};
global.location = {hash: ''};
let detail = {name:'Test', delivery:'in_main', tasks:{a:{status:'running'}}, waves:[{tasks:['a']}, {tasks:[]}]};
let calls = [];
global.fetch = async url => { calls.push(url); return {ok:true, json:async () => detail}; };
let views = [], time = 10, duration = 10, draws = [];
global.window = {snodoPlan: {
 timeline: {build: d => ({duration:d.duration || 10, live:{running:true}})},
 layout: {build: () => ({})}, modal: {create: () => ({close(){}})},
 render: {create: (host, layout, timeline, opts) => { views.push(opts.view); return {getView:()=>({x:3}), destroy(){}, draw(t){draws.push(t)}}; }},
 legend: {create: () => ({destroy(){}})},
 controls: {create: () => ({getTime:()=>time, setTime:t=>{time=t}, setDuration:d=>{duration=d; time=Math.min(time,d)}, destroy(){}})}
}};
eval(fs.readFileSync(process.argv[1], 'utf8'));
(async () => {
 const host = new Node('div');
 const mount = window.snodoPlan.mount(host, {project:'p', plan:'x'});
 assert.equal(typeof mount.refresh, 'function'); assert.equal(typeof mount.destroy, 'function');
 await mount.refresh();
 const chip = host.children[0].children[0].children[0].children[1];
 assert.equal(chip.textContent, 'running · wave 1 of 2');
 assert.equal(chip.className, 'plan-delivery plan-running');
 detail = {...detail, duration:20}; await mount.refresh();
 assert.deepEqual(views[1], {x:3}); assert.equal(time,20); assert.equal(draws.at(-1),20);
 time = 5; detail = {...detail, duration:30}; await mount.refresh(); assert.equal(time,5);
 detail = {...detail, tasks:{a:{status:'completed'}}}; await mount.refresh();
 assert.equal(host.children[0].children[0].children[0].children[1].textContent, 'in main');
 assert(calls.every(url => url.startsWith('/api/plan?')));
 mount.destroy(); assert.equal(host.children.length,0);
})().catch(e => { console.error(e); process.exitCode = 1; });
'''
    subprocess.run(["node", "-e", js, str(script)], check=True)


def test_hash_view_navigation_polling_and_messages() -> None:
    script = Path(__file__).parents[2] / "snodo/web/static/plan.js"
    js = r'''
const assert = require('assert');
const fs = require('fs');
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.parentNode = null; }
  append(...nodes) { nodes.forEach(n => { n.parentNode = this; this.children.push(n); }); }
  replaceChildren(...nodes) { this.children.forEach(n => n.parentNode = null); this.children = []; this.append(...nodes); }
  remove() { if (this.parentNode) { const p = this.parentNode; p.children.splice(p.children.indexOf(this), 1); this.parentNode = null; } }
}
global.document = {createElement: tag => new Node(tag), head: {append: s => s.onload()}};
global.location = {hash: '#/plan'};
let status = 200, calls = [], handlers = [];
global.fetch = async url => { calls.push(url); if (status === 0) throw Error('offline'); return {ok: status === 200, status, json: async () => ({name:'Plan'})}; };
global.window = {snodoPlan: {
 timeline: {build: () => ({duration:10})}, layout: {build: () => ({})},
 modal: {create: () => ({close(){}})}, legend: {create: () => ({destroy(){}})},
 render: {create: (host, layout, timeline, opts) => { handlers.push(opts); return {destroy(){}, draw(){}}; }},
 controls: {create: () => ({destroy(){}})}
}};
eval(fs.readFileSync(process.argv[1], 'utf8'));
(async () => {
 const host = new Node('main');
 await window.snodoViews.plan(host);
 assert.equal(host.children[0].textContent, 'Select a project and plan. ');
 assert.equal(host.children[0].children[0].href, '#/plans');
 location.hash = '#/plan?project=local&plan=first';
 await window.snodoViews.plan(host);
 assert.equal(calls[0], '/api/plan/links?project=local&plan=first');
 assert.equal(calls[1], '/api/plan?project=local&plan=first');
 assert.equal(host.children[0].className, 'plan-view');
 await window.snodoViews.plan(host);
 assert.equal(calls.length, 4); assert.equal(handlers.length, 1);
 handlers[0].onSelectPlan('other/plan', 'remote & co');
 assert.equal(location.hash, '/plan?project=remote+%26+co&plan=other%2Fplan');
 location.hash = '#/plan?project=local&plan=first';
 status = 404; await window.snodoViews.plan(host);
 assert.equal(host.children[0].textContent, 'This plan was not found.');
 status = 0; await window.snodoViews.plan(host);
 assert.equal(host.children[0].textContent, 'The plan graph could not be loaded.');
 status = 200; await window.snodoViews.plan(host);
 assert.equal(host.children[0].className, 'plan-view');
 assert(calls.every(url => url.startsWith('/api/plan')));
})().catch(e => { console.error(e); process.exitCode = 1; });
'''
    subprocess.run(["node", "-e", js, str(script)], check=True)
