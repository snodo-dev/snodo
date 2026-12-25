import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan.js"

HARNESS = r"""
const assert = require('assert');
const fs = require('fs');
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.parentNode = null; }
  append(...nodes) { nodes.forEach(n => { n.parentNode = this; this.children.push(n); }); }
  replaceChildren(...nodes) { this.children.forEach(n => n.parentNode = null); this.children = []; this.append(...nodes); }
  replaceWith(node) { const p = this.parentNode; p.children[p.children.indexOf(this)] = node; node.parentNode = p; this.parentNode = null; }
  remove() { if (this.parentNode) { const p = this.parentNode; p.children.splice(p.children.indexOf(this), 1); this.parentNode = null; } }
}
let logs = [];
console.error = (...args) => { logs.push(args); };
global.document = {createElement: tag => new Node(tag), head: {append: s => s.onload()}};
global.location = {hash: ''};
global.window = {snodoPlan: {
 timeline: {build: d => ({duration:10})},
 layout: {build: () => ({})},
 modal: {create: () => ({close(){}})},
 render: {create: () => ({getView:()=>({}), destroy(){}, draw(){}})},
 legend: {create: () => ({destroy(){}})},
 controls: {create: () => ({getTime:()=>0, setTime(){}, setDuration(){}, destroy(){}})}
}};
eval(fs.readFileSync(process.argv[1], 'utf8'));
"""


def _run(body: str) -> None:
    js = HARNESS + body
    subprocess.run(["node", "-e", js, str(SCRIPT)], check=True)


def test_refresh_logs_unexpected_error_once() -> None:
    _run(r"""
(async () => {
 const error = new Error('boom');
 const host = new Node('div');
 const source = {detail: async () => { throw error; }};
 const mount = window.snodoPlan.mount(host, {project:'p', plan:'x', source});
 await mount.refresh();
 assert.equal(host.children[0].textContent, 'The plan graph could not be loaded.');
 assert.equal(logs.length, 1);
 assert(logs[0].some(arg => arg === error), 'console.error should include the caught error');
 mount.destroy();
})().catch(e => { process.stderr.write(String(e.stack || e)); process.exitCode = 1; });
""")


def test_refresh_not_found_does_not_log() -> None:
    _run(r"""
(async () => {
 const host = new Node('div');
 const source = {detail: async () => { throw new Error('not found'); }};
 const mount = window.snodoPlan.mount(host, {project:'p', plan:'x', source});
 await mount.refresh();
 assert.equal(host.children[0].textContent, 'This plan was not found.');
 assert.equal(logs.length, 0);
 mount.destroy();
})().catch(e => { process.stderr.write(String(e.stack || e)); process.exitCode = 1; });
""")


def test_refresh_stale_or_destroyed_does_not_log() -> None:
    _run(r"""
(async () => {
 let rejectFirst;
 const first = new Promise((_, reject) => { rejectFirst = reject; });
 let call = 0;
 const host = new Node('div');
 const source = {detail: () => (++call === 1 ? first : Promise.resolve({name:'Plan', tasks:{}}))};
 const mount = window.snodoPlan.mount(host, {project:'p', plan:'x', source});
 const stale = mount.refresh();
 const fresh = mount.refresh();
 rejectFirst(new Error('stale boom'));
 await Promise.all([stale, fresh]);
 assert.equal(host.children[0].className, 'plan-view');
 assert.equal(logs.length, 0);
 mount.destroy();

 let rejectDestroyed;
 const pending = new Promise((_, reject) => { rejectDestroyed = reject; });
 const destroyedHost = new Node('div');
 const destroyedMount = window.snodoPlan.mount(destroyedHost, {project:'p', plan:'x', source: {detail: () => pending}});
 const destroyedRefresh = destroyedMount.refresh();
 destroyedMount.destroy();
 rejectDestroyed(new Error('destroyed boom'));
 await destroyedRefresh;
 assert.equal(logs.length, 0);
})().catch(e => { process.stderr.write(String(e.stack || e)); process.exitCode = 1; });
""")


def test_refresh_console_error_does_not_change_rendering() -> None:
    _run(r"""
(async () => {
 console.error = () => { throw new Error('console broke'); };
 const host = new Node('div');
 const source = {detail: async () => { throw new Error('boom'); }};
 const mount = window.snodoPlan.mount(host, {project:'p', plan:'x', source});
 await mount.refresh();
 assert.equal(host.children[0].textContent, 'The plan graph could not be loaded.');
 mount.destroy();
})().catch(e => { process.stderr.write(String(e.stack || e)); process.exitCode = 1; });
""")
