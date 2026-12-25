import re
import subprocess
from pathlib import Path


STATIC = Path(__file__).parents[2] / "snodo/web/static"


def test_facts_source_and_styles() -> None:
    source = (STATIC / "plan.js").read_text()
    files = re.search(r"const files = \[(.*?)\];", source).group(1)
    assert re.findall(r'"([^"]+)"', files)[-2:] == ["plan-now", "plan-facts"]
    assert source.index("root.append(factsHost)") > source.index(
        "root.append(heading, sceneHost, nowHost, legendHost, controlsHost)"
    )
    assert "sceneHost.append(factsHost)" not in source
    assert 'window.snodoPlan.facts && typeof window.snodoPlan.facts.create' in source
    css = (STATIC / "plan.css").read_text()
    assert re.search(r"\.plan-facts-host\s*\{[^}]*pointer-events:\s*none", css)
    assert re.search(r"\.plan-facts-host \.plan-facts\s*\{[^}]*pointer-events:\s*auto", css)
    assert re.search(r"@media\s*\(max-width:\s*899px\)\s*\{\s*\.plan-facts-host\s*\{\s*display:\s*none", css)


def test_facts_lifecycle_and_refreshes() -> None:
    js = r'''
const assert = require('assert');
const fs = require('fs');
class Node {
  constructor() { this.children = []; this.parentNode = null; this.style = {}; this.offsetTop = 100; this.offsetLeft = 0; this.clientWidth = 1100; }
  append(...nodes) { nodes.forEach(n => { n.parentNode = this; this.children.push(n); }); }
  replaceChildren(...nodes) { this.children.forEach(n => n.parentNode = null); this.children = []; this.append(...nodes); }
  replaceWith(n) { const p = this.parentNode; p.children[p.children.indexOf(this)] = n; n.parentNode = p; this.parentNode = null; }
  remove() { if (this.parentNode) { const p = this.parentNode; p.children.splice(p.children.indexOf(this), 1); this.parentNode = null; } }
}
global.document = {createElement: () => new Node(), head: {append: s => s.onload()}};
global.location = {hash: ''};
let detail = {name:'First'}, builds = 0, creates = 0, destroys = 0, updates = [], scripts = [];
const renderModule = {create: () => ({getView:()=>({}), destroy(){}, draw(){}})};
document.head.append = s => { scripts.push(s.src); if (s.src.endsWith('/plan-render.js')) window.snodoPlan.render = renderModule; s.onload(); };
global.fetch = async () => ({ok:true, json:async () => detail});
global.window = {snodoPlan: {
 timeline: {build: d => ({duration: 1, name: d.name, serial: ++builds})},
 layout: {build: () => ({width:1100, nodes:[{kind:'plan', y:40}]})},
 modal: {create: () => ({close(){}})},
 legend: {create: () => ({destroy(){}})},
 controls: {create: () => ({getTime:()=>0, setDuration(){}, destroy(){}})},
 facts: {create: host => { creates++; return {update: (...args) => updates.push(args), destroy: () => destroys++}; }}
}};
eval(fs.readFileSync(process.argv[1], 'utf8'));
(async () => {
 const container = new Node();
 const mount = window.snodoPlan.mount(container, {project:'p', plan:'x'});
 await mount.refresh();
 const root = container.children[0], host = root.children[5];
 assert.equal(host.className, 'plan-facts-host');
 assert.equal(host.parentNode, root);
 assert.equal(host.style.top, '177px');
 assert.equal(creates, 1); assert.equal(updates.length, 1);
 assert.equal(updates[0][0], detail); assert.equal(updates[0][1].name, 'First');
 assert(Math.abs(updates[0][2] - Date.now()/1000) < 2);
 await mount.refresh();
 assert.equal(builds, 1); assert.equal(updates.length, 2); assert.strictEqual(updates[1][1], updates[0][1]);
 detail = {name:'Second'}; await mount.refresh();
 assert.equal(creates, 1); assert.equal(updates.length, 3); assert.equal(updates[2][1].name, 'Second');
 assert.strictEqual(root.children[5], host);
 assert(scripts.at(-1).endsWith('/plan-facts.js'));
 mount.destroy(); assert.equal(destroys, 1); assert.equal(host.parentNode, null);
})().catch(e => { console.error(e); process.exitCode = 1; });
'''
    subprocess.run(["node", "-e", js, str(STATIC / "plan.js")], check=True)
