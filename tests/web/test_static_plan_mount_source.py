import runpy
import subprocess
from pathlib import Path

EXISTING_PLAN_VIEW_TESTS = (
    "tests/web/test_static_plan_mount.py",
    "tests/web/test_static_plan_mount_now.py",
    "tests/web/test_plan_view_package.py",
)
SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan.js"


def _run(js: str) -> None:
    subprocess.run(["node", "-e", js, str(SCRIPT)], check=True)


def _harness(body: str) -> str:
    return (
        r"""
const assert = require('assert');
const fs = require('fs');
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.parentNode = null; }
  append(...nodes) { nodes.forEach(n => { n.parentNode = this; this.children.push(n); }); }
  replaceChildren(...nodes) { this.children.forEach(n => n.parentNode = null); this.children = []; this.append(...nodes); }
  replaceWith(node) { const p = this.parentNode; p.children[p.children.indexOf(this)] = node; node.parentNode = p; this.parentNode = null; }
  remove() { if (this.parentNode) { const p = this.parentNode; p.children.splice(p.children.indexOf(this), 1); this.parentNode = null; } }
}
let scripts = [];
global.document = {createElement: tag => new Node(tag), head: {append: s => { scripts.push(s); s.onload(); }},
  addEventListener(){}, removeEventListener(){}};
global.location = {hash: ''};
let detail = {name:'Cloud', tasks:{a:{status:'in_progress'}}};
let rendered = [];
let fetches = 0;
global.fetch = async () => { fetches += 1; throw new Error('fetch should not be called'); };
global.window = {snodoPlan: {
 timeline: {build: d => ({duration:10})},
 layout: {build: () => ({})},
 modal: {create: () => ({close(){}, open(){}, show(){}, fail(){}})},
 render: {create: (host, layout, timeline, opts) => { rendered.push(opts); return {getView:()=>({}), destroy(){}, draw(){}}; }},
 legend: {create: () => ({destroy(){}})},
 controls: {create: () => ({getTime:()=>0, setTime(){}, setDuration(){}, destroy(){}})}
}};
eval(fs.readFileSync(process.argv[1], 'utf8'));
"""
        + body
    )


def test_injected_source_renders_without_fetch_or_modules() -> None:
    _run(
        _harness(r"""
(async () => {
 const host = new Node('div');
 const source = { detail: async () => detail };
 const mount = window.snodoPlan.mount(host, {project:'p', plan:'x', source, withLinks:true});
 await mount.refresh();
 assert.equal(host.children[0].className, 'plan-view');
 assert.equal(scripts.length, 0);
 assert.equal(fetches, 0);
 assert.equal(rendered[0].onSelectStage, undefined);
 assert(host.children[0].children[2].children.length === 0);
 mount.destroy();
})().catch(e => { console.error(e); process.exitCode = 1; });
""")
    )


def test_injected_source_not_found_message() -> None:
    _run(
        _harness(r"""
(async () => {
 const host = new Node('div');
 const source = { detail: async () => { throw new Error('not found'); } };
 const mount = window.snodoPlan.mount(host, {project:'p', plan:'x', source});
 await mount.refresh();
 assert.equal(host.children[0].textContent, 'This plan was not found.');
 assert.equal(scripts.length, 0);
 mount.destroy();
})().catch(e => { console.error(e); process.exitCode = 1; });
""")
    )


def test_source_without_stage_or_links_refreshes() -> None:
    _run(
        _harness(r"""
(async () => {
 const host = new Node('div');
 const source = { detail: async () => ({name:'Cloud', tasks:{a:{status:'running'}}}) };
 const mount = window.snodoPlan.mount(host, {project:'p', plan:'x', source, withLinks:true});
 await mount.refresh();
 assert.equal(host.children[0].className, 'plan-view');
 assert.equal(rendered[0].onSelectStage, undefined);
 assert.equal(scripts.length, 0);
 assert.equal(fetches, 0);
 mount.destroy();
})().catch(e => { console.error(e); process.exitCode = 1; });
""")
    )


def test_detail_without_now_refreshes_without_live_block() -> None:
    _run(
        _harness(r"""
(async () => {
 window.snodoPlan.now = {create: host => ({update(d){ host.replaceChildren(); }, tick(){}, destroy(){ host.replaceChildren(); }})};
 const host = new Node('div');
 const source = { detail: async () => ({name:'Cloud', tasks:{a:{status:'running'}}}) };
 const mount = window.snodoPlan.mount(host, {project:'p', plan:'x', source});
 await mount.refresh();
 assert.equal(host.children[0].className, 'plan-view');
 assert.equal(host.children[0].children[2].children.length, 0);
 assert.equal(scripts.length, 0);
 assert.equal(fetches, 0);
 mount.destroy();
})().catch(e => { console.error(e); process.exitCode = 1; });
""")
    )


def test_existing_plan_view_tests_still_pass() -> None:
    root = Path(__file__).parents[2]
    for relative in EXISTING_PLAN_VIEW_TESTS:
        namespace = runpy.run_path(str(root / relative))
        for name, value in namespace.items():
            if name.startswith("test_") and callable(value):
                value()
