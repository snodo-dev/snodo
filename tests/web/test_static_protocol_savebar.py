from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).parents[2]
SOURCE = ROOT / "snodo/web/static/protocol-savebar.js"


def test_bar_interactions_and_gates() -> None:
    node = shutil.which("node")
    assert node is not None
    source = SOURCE.read_text(encoding="utf-8")
    mockup = (ROOT / "docs/design/protocol-editor.html").read_text(encoding="utf-8")
    assert "innerHTML" not in source and "insertAdjacentHTML" not in source
    for class_name in ("bar", "wrap", "pill aut", "dim", "sp", "btn", "btn pri", "diff", "box", "a", "d", "c", "show"):
        assert f'"{class_name}"' in source
        assert f'class="{class_name}"' in mockup or class_name in ("a", "d", "c", "show")

    harness = r"""
const assert = require('node:assert/strict');
(async () => {
class E {
  constructor(tag) { this.tagName=tag; this.children=[]; this.className=''; this.textContent=''; this.disabled=false; this.listeners={}; this.isConnected=true; this.classList={add:c=>{this.className += ` ${c}`},remove:c=>{this.className=this.className.split(' ').filter(x=>x!==c).join(' ')}}; }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.append(node); }
  replaceChildren(...nodes) { this.children=nodes; }
  addEventListener(name,fn) { this.listeners[name]=fn; }
  setAttribute() {}
  querySelector(selector) { return selector === '.live .pill' ? pill : null; }
  click() { return this.listeners.click?.(); }
}
const pill = new E('span');
pill.className='pill pass'; pill.textContent='schema valid';
global.document={createElement:tag=>new E(tag),createTextNode:text=>({textContent:text})};
global.window={};
const protocol = process.argv[1], savebar = process.argv[2];
eval(protocol); const api=window.snodoProtocol; const root=new E('root');
api.state.container=root; api.state.project='demo';
const original=[{id:'v',type:'quality',phase:'pre_execute',severity_cap:'none',tools:[],criteria:['original']}];
api.state.data={etag:'etag-1',page_token:'token-1',validators:original,rules:[]};
api.state.original={validators:JSON.parse(JSON.stringify(original))}; api.state.validators=JSON.parse(JSON.stringify(original));
root.querySelector=()=>pill;
let responses=[], calls=[];
global.fetch=async (url,opts)=>{calls.push({url,body:JSON.parse(opts.body)}); const item=responses.shift(); return {ok:item.ok,json:async()=>item.body};};
api.registerRenderer(()=>{}); eval(savebar);
const find=(node,pred)=>{if(pred(node))return node;for(const child of node.children||[]){const found=find(child,pred);if(found)return found;}return null;};
const parts=()=>({bar:find(root,n=>n.className==='bar'),buttons:(find(root,n=>n.className==='sp')||{}).children||[]});
let p=parts();
assert.equal(p.buttons[0].textContent,'Discard'); assert.equal(p.buttons[1].textContent,'Review diff'); assert.equal(p.buttons[2].textContent,'Save to protocol.yml');
assert.deepEqual(p.buttons.map(b=>b.disabled),[true,true,true]);
assert.equal(find(p.bar,n=>n.className==='pill aut').textContent,'0 changes');
assert.equal(find(p.bar,n=>n.className==='dim').textContent,'No unsaved edits.');
api.state.validators[0].criteria=['']; api.notify(); p=parts();
assert.deepEqual(p.buttons.map(b=>b.disabled),[false,true,true]);
assert.equal(find(p.bar,n=>n.className==='dim').textContent,'A criterion is empty. Fill it or remove it before saving.');
assert.equal(pill.className,'pill abs'); assert.equal(pill.textContent,'empty criterion');
api.state.validators[0].criteria=['edited']; api.notify(); p=parts();
assert.equal(find(p.bar,n=>n.className==='dim').textContent,'Unsaved edits in v.');
assert.deepEqual(p.buttons.map(b=>b.disabled),[false,false,false]);
responses.push({ok:true,body:{diff:'failure',changes:[{}],valid:false,rules:[{ok:false}]}});
await p.buttons[1].click();
let overlay=find(root,n=>n.className==='diff show'); assert.ok(overlay);
assert.deepEqual(parts().buttons.map(b=>b.disabled),[false,true,true]);
assert.equal(find(overlay,n=>n.textContent==='Write file').disabled,true);
find(overlay,n=>n.textContent==='Back').click();
responses.push({ok:true,body:{diff:'--- old\n+++ new\n@@ -1 +1 @@\n-old\n+new\n',changes:[{}],valid:true,rules:[]}});
await p.buttons[1].click();
overlay=find(root,n=>n.className==='diff show'); assert.ok(overlay);
assert.equal(overlay.children[0].children[0].children[0].textContent,'Review changes');
assert.equal(overlay.children[0].children[0].children[1].textContent,'1 change');
assert.equal(overlay.children[0].children[1].textContent,'A diff of .snodo/protocol.yml. Saving writes the file; committing and pushing stay with you.');
const pre=find(overlay,n=>n.tagName==='pre');
assert.deepEqual(pre.children.filter(n=>n.className).map(n=>[n.className,n.textContent]),[['c','--- old'],['c','+++ new'],['c','@@ -1 +1 @@'],['d','-old'],['a','+new']]);
assert.deepEqual(calls[0],{url:'/api/protocol/preview',body:{project:'demo',etag:'etag-1',edits:[{validator_id:'v',criteria:['edited']}]}});
const write=find(overlay,n=>n.textContent==='Write file');
responses.push({ok:false,body:{error:'disk changed'}}); await write.click();
assert.equal(find(root,n=>n.className==='diff show'),null);
assert.equal(api.state.validators[0].criteria[0],'edited');
assert.equal(find(parts().bar,n=>n.className==='dim').textContent,'disk changed');
responses.push({ok:true,body:{diff:'diff',changes:[{}],valid:true,rules:[]}}); await parts().buttons[1].click();
overlay=find(root,n=>n.className==='diff show');
responses.push({ok:false,body:{error:'invalid protocol'}}); await find(overlay,n=>n.textContent==='Write file').click();
assert.equal(find(root,n=>n.className==='diff show'),null);
assert.equal(api.state.validators[0].criteria[0],'edited');
assert.equal(find(parts().bar,n=>n.className==='dim').textContent,'invalid protocol');
assert.deepEqual(calls[2],{url:'/api/protocol/save',body:{project:'demo',etag:'etag-1',page_token:'token-1',edits:[{validator_id:'v',criteria:['edited']}]}});
responses.push({ok:true,body:{diff:'diff',changes:[{}],valid:true,rules:[]}});
responses.push({ok:true,body:{etag:'etag-2',page_token:'token-2',validators:[{...original[0],criteria:['saved']}],rules:[],backup:'protocol.yml.bak-20261217T220000Z'}});
await parts().buttons[2].click(); overlay=find(root,n=>n.className==='diff show');
await find(overlay,n=>n.textContent==='Write file').click();
assert.equal(api.state.validators[0].criteria[0],'saved');
assert.equal(find(parts().bar,n=>n.className==='dim').textContent,'Written to .snodo/protocol.yml. Backup saved as protocol.yml.bak-20261217T220000Z. Commit and push when ready.');
assert.equal(api.state.data.etag,'etag-2');
api.state.validators[0].criteria=['temporary']; api.notify(); await parts().buttons[0].click();
assert.equal(api.state.validators[0].criteria[0],'saved');
assert.equal(find(parts().bar,n=>n.className==='dim').textContent,'No unsaved edits.');
})().catch(error => { console.error(error); process.exitCode=1; });
"""
    protocol = (ROOT / "snodo/web/static/protocol.js").read_text(encoding="utf-8")
    result = subprocess.run([node, "-e", harness, protocol, source], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_savebar_behavior_and_mockup_contract() -> None:
    """Keep the acceptance coverage under the canonical accountability name."""
    test_bar_interactions_and_gates()


def test_savebar_builds_mockup_structure_and_copy_without_html() -> None:
    source = SOURCE.read_text(encoding="utf-8")
    mockup = (ROOT / "docs/design/protocol-editor.html").read_text(encoding="utf-8")
    assert "innerHTML" not in source and "insertAdjacentHTML" not in source
    for class_name in ("bar", "wrap", "pill aut", "dim", "sp", "btn", "btn pri", "diff", "box", "a", "d", "c", "show"):
        assert f'"{class_name}"' in source
        assert f'class="{class_name}"' in mockup or class_name in ("a", "d", "c", "show")
    for copy in (
        "No unsaved edits.",
        "Unsaved edits in",
        "A criterion is empty. Fill it or remove it before saving.",
        "Review changes",
        "A diff of .snodo/protocol.yml. Saving writes the file; committing and pushing stay with you.",
        "Write file",
        "Written to .snodo/protocol.yml. Commit and push when ready.",
        "Backup saved as",
    ):
        assert copy in source


def test_protocol_backups_control_lists_confirms_restores_and_shows_errors() -> None:
    node = shutil.which("node")
    assert node is not None
    protocol = ROOT / "snodo/web/static/protocol.js"
    source = protocol.read_text(encoding="utf-8")
    assert "innerHTML" not in source and "insertAdjacentHTML" not in source
    for endpoint in ("/api/protocol/backups", "/api/protocol/restore"):
        assert endpoint in source
    assert "window.confirm" in source
    for copy in (
        "Backups",
        "Saved copies of .snodo/protocol.yml, newest first. Restoring saves the current file as a backup first.",
        "Restore",
        "The current file is saved as a backup first; committing and pushing stay with you.",
        "Backups could not be read.",
        "That backup could not be restored.",
    ):
        assert copy in source

    harness = r"""
const assert = require('node:assert/strict');
(async () => {
class E {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.className = ''; this.textContent = '';
    this.disabled = false; this.listeners = {}; this.attrs = {}; this.parent = null; this.type = '';
  }
  append(...nodes) { for (const node of nodes) { this.children.push(node); if (node && typeof node === 'object') node.parent = this; } }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((node) => node !== this); this.parent = null; }
  replaceWith(node) { if (!this.parent) return; const index = this.parent.children.indexOf(this); this.parent.children[index] = node; node.parent = this.parent; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  setAttribute(name, value) { this.attrs[name] = value; }
  querySelector(selector) {
    if (!selector || !selector.startsWith('.')) return null;
    const cls = selector.slice(1);
    return flatten(this).slice(1).find((node) => (node.className || '').split(' ').includes(cls)) || null;
  }
  click() { return this.listeners.click?.(); }
}
function flatten(node) { return [node, ...((node && node.children) || []).flatMap(flatten)]; }
global.document = { createElement: (tag) => new E(tag), createTextNode: (text) => ({ textContent: text }) };
global.window = {};
eval(process.argv[1]);
const api = window.snodoProtocol;
const root = new E('root');
api.state.project = 'demo';
api.state.projects = [{ name: 'demo' }];
api.state.loaded = true;
const original = [{ id: 'v', type: 'quality', phase: 'pre_execute', severity_cap: 'none', tools: [], criteria: ['original'] }];
api.state.data = { etag: 'etag-1', page_token: 'token-1', protocol: { name: 'Example', version: '1.2' }, validators: original, rules: [] };
api.state.original = JSON.parse(JSON.stringify(api.state.data));
api.state.validators = JSON.parse(JSON.stringify(original));
api.registerRenderer(() => {});
let responses = [], calls = [];
global.fetch = async (url, opts = {}) => {
  const call = { url, method: opts.method || 'GET' };
  if (opts.body !== undefined) call.body = JSON.parse(opts.body);
  if (opts.headers) call.headers = opts.headers;
  calls.push(call);
  const item = responses.shift();
  if (!item) throw new Error('unexpected fetch ' + url);
  return { ok: item.ok, json: async () => item.body };
};
const find = (node, pred) => { if (pred(node)) return node; for (const child of (node && node.children) || []) { const found = find(child, pred); if (found) return found; } return null; };
const text = (node) => (node.textContent || '') + ((node && node.children) || []).map(text).join('');
await window.snodoViews.protocol(root);
const backupsButton = () => find(root, (node) => node.tagName === 'button' && node.textContent === 'Backups');
const restoreButton = () => find(root, (node) => node.tagName === 'button' && node.textContent === 'Restore');
assert.ok(backupsButton());
responses.push({ ok: true, body: [
  { name: 'protocol.yml.bak-old', size: 42, modified: '2026-12-16T10:00:00Z' },
  { name: 'protocol.yml.bak-new', size: 1536, modified: '2026-12-17T10:00:00Z' },
] });
await backupsButton().click();
assert.deepEqual(calls[0], { url: '/api/protocol/backups?project=demo', method: 'GET' });
assert.ok(find(root, (node) => node.className === 'sec backups-section'));
const rows = find(root, (node) => node.className === 'rules').children;
assert.equal(rows.length, 2);
assert.equal(rows[0].children[0].textContent, 'protocol.yml.bak-new');
assert.equal(rows[1].children[0].textContent, 'protocol.yml.bak-old');
assert.notEqual(rows[0].children[1].textContent, '2026-12-17T10:00:00Z');
assert.notEqual(rows[0].children[1].textContent, 'time unknown');
assert.equal(rows[0].children[2].textContent, '1.5 KB');
assert.equal(rows[1].children[2].textContent, '42 B');
let confirmations = [];
window.confirm = (message) => { confirmations.push(message); return false; };
await rows[0].children[3].click();
assert.equal(calls.length, 1);
assert.ok(confirmations[0].includes('protocol.yml.bak-new'));
assert.ok(confirmations[0].includes('backup'));
assert.equal(api.state.data.etag, 'etag-1');
window.confirm = (message) => { confirmations.push(message); return true; };
responses.push({ ok: true, body: {
  etag: 'etag-2', page_token: 'token-2', protocol: { name: 'Restored', version: '2.0' },
  validators: [{ ...original[0], criteria: ['restored'] }], rules: [], backup: 'protocol.yml.bak-before-restore',
} });
await restoreButton().click();
assert.deepEqual(calls[1], {
  url: '/api/protocol/restore', method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: { project: 'demo', name: 'protocol.yml.bak-new', etag: 'etag-1', page_token: 'token-1' },
});
assert.equal(api.state.data.etag, 'etag-2');
assert.equal(api.state.data.page_token, 'token-2');
assert.equal(api.state.validators[0].criteria[0], 'restored');
assert.ok(text(root).includes('Restored · v2.0'));
let notice = find(root, (node) => node.className === 'view-message');
assert.ok(notice.textContent.includes('protocol.yml.bak-new'));
assert.ok(notice.textContent.includes('protocol.yml.bak-before-restore'));
responses.push({ ok: false, body: { error: 'The file changed on disk.' } });
await restoreButton().click();
assert.deepEqual(calls[2].body, { project: 'demo', name: 'protocol.yml.bak-new', etag: 'etag-2', page_token: 'token-2' });
assert.equal(api.state.data.etag, 'etag-2');
assert.equal(api.state.validators[0].criteria[0], 'restored');
notice = find(root, (node) => node.className === 'view-message');
assert.equal(notice.textContent, 'The file changed on disk.');
await backupsButton().click();
assert.equal(find(root, (node) => node.className === 'sec backups-section'), null);
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run(
        [node, "-e", harness, source], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_savebar_counts_describes_discards_and_saves_scalar_edits() -> None:
    node = shutil.which("node")
    assert node is not None
    source = SOURCE.read_text(encoding="utf-8")
    harness = r"""
const assert = require('node:assert/strict');
(async () => {
class E {
  constructor(tag) { this.tagName=tag; this.children=[]; this.className=''; this.textContent=''; this.disabled=false; this.listeners={}; this.isConnected=true; this.classList={add:c=>{this.className += ` ${c}`},remove:c=>{this.className=this.className.split(' ').filter(x=>x!==c).join(' ')}}; }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.append(node); }
  replaceChildren(...nodes) { this.children=nodes; }
  addEventListener(name,fn) { this.listeners[name]=fn; }
  setAttribute() {}
  querySelector(selector) { return selector === '.live .pill' ? pill : null; }
  click() { return this.listeners.click?.(); }
}
const pill = new E('span');
pill.className='pill pass'; pill.textContent='schema valid';
global.document={createElement:tag=>new E(tag),createTextNode:text=>({textContent:text})};
global.window={};
const protocol = process.argv[1], savebar = process.argv[2];
eval(protocol); const api=window.snodoProtocol; const root=new E('root');
api.state.container=root; api.state.project='demo';
const validators=[{id:'v',type:'quality',phase:'pre_execute',severity_cap:'none',tools:[],criteria:['original']}];
const execution={max_retries:3,parallel_runs:1};
api.state.data={etag:'etag-1',page_token:'token-1',execution,validators,rules:[]};
api.state.original=JSON.parse(JSON.stringify(api.state.data));
api.state.validators=JSON.parse(JSON.stringify(validators));
root.querySelector=()=>pill;
let responses=[], calls=[];
global.fetch=async (url,opts)=>{calls.push({url,body:JSON.parse(opts.body)}); const item=responses.shift(); return {ok:item.ok,json:async()=>item.body};};
api.registerRenderer(()=>{}); eval(savebar);
const find=(node,pred)=>{if(pred(node))return node;for(const child of node.children||[]){const found=find(child,pred);if(found)return found;}return null;};
const parts=()=>({bar:find(root,n=>n.className==='bar'),buttons:(find(root,n=>n.className==='sp')||{}).children||[]});
let p=parts();
assert.equal(find(p.bar,n=>n.className==='dim').textContent,'No unsaved edits.');
assert.deepEqual(p.buttons.map(b=>b.disabled),[true,true,true]);
api.setScalar('execution.max_retries','5'); p=parts();
assert.equal(find(p.bar,n=>n.className==='pill aut').textContent,'1 change');
assert.equal(find(p.bar,n=>n.className==='dim').textContent,'Unsaved edits in execution.max_retries.');
assert.deepEqual(p.buttons.map(b=>b.disabled),[false,false,false]);
api.state.validators[0].criteria=['edited'];
api.state.validators[0].phase='post_execute';
api.setScalar('queue.parallel_runs','2');
p=parts();
assert.equal(find(p.bar,n=>n.className==='pill aut').textContent,'4 changes');
assert.equal(find(p.bar,n=>n.className==='dim').textContent,'Unsaved edits in v, execution.max_retries, queue.parallel_runs.');
assert.deepEqual(p.buttons.map(b=>b.disabled),[false,false,false]);
await p.buttons[0].click(); p=parts();
assert.deepEqual(api.state.scalars,{});
assert.equal(api.state.validators[0].criteria[0],'original');
assert.equal(api.state.validators[0].phase,'pre_execute');
assert.equal(find(p.bar,n=>n.className==='pill aut').textContent,'0 changes');
assert.equal(find(p.bar,n=>n.className==='dim').textContent,'No unsaved edits.');
assert.deepEqual(p.buttons.map(b=>b.disabled),[true,true,true]);
api.state.validators[0].criteria=['saved-candidate']; api.notify();
api.setScalar('execution.max_retries','7');
api.setScalar('queue.parallel_runs','2');
p=parts();
assert.equal(find(p.bar,n=>n.className==='dim').textContent,'Unsaved edits in v, execution.max_retries, queue.parallel_runs.');
responses.push({ok:true,body:{diff:'diff',changes:[{},{},{}],valid:true,rules:[]}});
await p.buttons[2].click();
let overlay=find(root,n=>n.className==='diff show'); assert.ok(overlay);
responses.push({ok:true,body:{etag:'etag-2',page_token:'token-2',execution:{max_retries:7,parallel_runs:2},validators:[{...validators[0],criteria:['saved-candidate']}],rules:[]}});
await find(overlay,n=>n.textContent==='Write file').click();
assert.deepEqual(calls[1],{url:'/api/protocol/save',body:{project:'demo',etag:'etag-1',page_token:'token-1',edits:[{validator_id:'v',criteria:['saved-candidate']},{section:'execution',field:'max_retries',value:7},{section:'queue',field:'parallel_runs',value:2}]}});
assert.deepEqual(api.state.scalars,{});
assert.deepEqual(api.changes(),[]);
assert.equal(api.state.data.etag,'etag-2');
assert.equal(api.state.data.execution.max_retries,7);
assert.equal(api.state.validators[0].criteria[0],'saved-candidate');
p=parts();
assert.equal(find(p.bar,n=>n.className==='pill aut').textContent,'0 changes');
assert.deepEqual(p.buttons.map(b=>b.disabled),[true,true,true]);
api.setScalar('execution.max_retries','9'); api.notify();
await parts().buttons[0].click(); p=parts();
assert.deepEqual(api.state.scalars,{});
assert.equal(find(p.bar,n=>n.className==='dim').textContent,'No unsaved edits.');
})().catch(error => { console.error(error); process.exitCode=1; });
"""
    protocol = (ROOT / "snodo/web/static/protocol.js").read_text(encoding="utf-8")
    result = subprocess.run([node, "-e", harness, protocol, source], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
