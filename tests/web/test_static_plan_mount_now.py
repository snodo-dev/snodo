import subprocess
from pathlib import Path


def test_now_cards_and_timer_lifecycle() -> None:
    static = Path(__file__).parents[2] / "snodo/web/static"
    js = r'''
const assert = require('assert');
const fs = require('fs');
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.parentNode = null; this.classList = {add: () => {}}; }
  append(...nodes) { nodes.forEach(n => { n.parentNode = this; this.children.push(n); }); }
  replaceChildren(...nodes) { this.children.forEach(n => n.parentNode = null); this.children = []; this.append(...nodes); }
  replaceWith(node) { const p = this.parentNode; p.children[p.children.indexOf(this)] = node; node.parentNode = p; this.parentNode = null; }
  remove() { if (this.parentNode) { const p = this.parentNode; p.children.splice(p.children.indexOf(this), 1); this.parentNode = null; } }
}
let listener;
global.document = {hidden: false, createElement: tag => new Node(tag), head: {append: s => s.onload()},
  addEventListener: (name, fn) => { assert.equal(name, 'visibilitychange'); listener = fn; },
  removeEventListener: (name, fn) => { assert.equal(fn, listener); listener = undefined; }};
global.location = {hash: ''};
let timers = new Map(), nextTimer = 0;
global.setInterval = (fn, delay) => { assert.equal(delay, 1000); const id = ++nextTimer; timers.set(id, fn); return id; };
global.clearInterval = id => timers.delete(id);
let detail = {name:'Test', tasks:{a:{status:'running', runs:[{started_at:100}]}}, now:{a:{model:'model'}}};
global.fetch = async () => ({ok:true, json:async () => detail});
global.window = {snodoPlan: {
  timeline: {build: () => ({duration:10})}, layout: {build: () => ({})},
  modal: {create: () => ({close(){}})}, legend: {create: () => ({destroy(){}})},
  render: {create: () => ({destroy(){}, draw(){}, getView(){}})},
  controls: {create: () => ({destroy(){}, getTime:()=>0, setDuration(){}})}
}};
eval(fs.readFileSync(process.argv[2], 'utf8'));
let ticks = [];
const create = window.snodoPlan.now.create;
window.snodoPlan.now.create = host => { const card = create(host); const tick = card.tick; card.tick = now => { ticks.push(now); tick(now); }; return card; };
eval(fs.readFileSync(process.argv[1], 'utf8'));
(async () => {
  const host = new Node('main');
  const mount = window.snodoPlan.mount(host, {project:'p', plan:'x'});
  await mount.refresh();
  const root = host.children[0], scene = root.children[1], cards = root.children[2];
  assert.equal(scene.className, 'plan-scene'); assert.equal(cards.className, 'plan-now-host');
  assert.equal(cards.children.length, 1); assert.equal(cards.children[0].children[0].textContent, 'a');
  assert.equal(timers.size, 1); const before = Date.now() / 1000; [...timers.values()][0]();
  assert(ticks[0] >= before && ticks[0] <= Date.now() / 1000);
  await mount.refresh(); assert.equal(cards.children.length, 1); assert.equal(timers.size, 1);
  document.hidden = true; listener(); assert.equal(timers.size, 0);
  document.hidden = false; listener(); assert.equal(timers.size, 1);
  detail = {...detail, tasks:{a:{status:'completed'}}}; await mount.refresh();
  assert.equal(cards.children.length, 0); assert.equal(timers.size, 0);
  detail = {...detail, tasks:{a:{status:'in_progress'}}}; await mount.refresh();
  assert.equal(cards.children.length, 1); assert.equal(timers.size, 1);
  mount.destroy(); assert.equal(timers.size, 0); assert.equal(cards.children.length, 0); assert.equal(listener, undefined);
})().catch(e => { console.error(e); process.exitCode = 1; });
'''
    subprocess.run(["node", "-e", js, str(static / "plan.js"), str(static / "plan-now.js")], check=True)
