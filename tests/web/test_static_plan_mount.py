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
