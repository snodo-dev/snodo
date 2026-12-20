"""Static and behavioral checks for the pending protocol proposal banner."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[2]
PROTOCOL = ROOT / "snodo" / "web" / "static" / "protocol.js"
SAVEBAR = ROOT / "snodo" / "web" / "static" / "protocol-savebar.js"

HARNESS_PREFIX = r"""
const assert = require('node:assert/strict');
class Element {
  constructor(tag) {
    this.tagName = tag; this.children = []; this.className = ''; this.textContent = '';
    this.disabled = false; this.listeners = {}; this.attrs = {}; this.parent = null;
    this.type = ''; this.dataset = {}; this.isConnected = true;
    this.classList = {
      add: (name) => { if (!this.className.split(' ').includes(name)) this.className += ` ${name}`; },
      remove: (name) => { this.className = this.className.split(' ').filter((item) => item !== name).join(' '); },
    };
  }
  append(...nodes) { for (const node of nodes) { this.children.push(node); if (node && typeof node === 'object') node.parent = this; } }
  appendChild(node) { this.append(node); }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((node) => node !== this); this.parent = null; }
  replaceWith(node) { if (!this.parent) return; const index = this.parent.children.indexOf(this); this.parent.children[index] = node; node.parent = this.parent; }
  addEventListener(name, fn) { this.listeners[name] = fn; }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return this.attrs[name] ?? null; }
  querySelector(selector) {
    if (!selector) return null;
    const cls = selector.split(' ').at(-1).replace(/^\./, '');
    return flatten(this).slice(1).find((node) => (node.className || '').split(' ').includes(cls)) || null;
  }
  click() { return this.listeners.click?.(); }
}
function flatten(node) { return [node, ...((node && node.children) || []).flatMap(flatten)]; }
const find = (node, pred) => { if (node && pred(node)) return node; for (const child of (node && node.children) || []) { const found = find(child, pred); if (found) return found; } return null; };
const text = (node) => (node.textContent || '') + ((node && node.children) || []).map(text).join('');
global.document = { createElement: (tag) => new Element(tag), createTextNode: (value) => ({ textContent: value }) };
global.window = {};
eval(process.argv[1]);
const api = window.snodoProtocol;
const root = new Element('root');
api.state.project = 'demo';
api.state.projects = [{ name: 'demo' }];
const base = {
  protocol: { name: 'Example', version: '1.2' },
  etag: 'etag-1', page_token: 'token-1',
  modes: [{ id: 'producer', name: 'Producer', validators: ['v'] }],
  validators: [{ id: 'v', type: 'quality', phase: 'pre_execute', severity_cap: 'none', tools: [], criteria: ['one'] }],
  execution: {
    max_retries: 3, branch_ttl_days: 7, max_recovery_depth: 3, max_total_fix_attempts: 10,
    branch_prefix: 'task', base_branch: null, parallel_runs: 1, non_blocking: false,
    delivery: 'local_merge', auto_merge: false,
  },
  rules: [],
};
let responses = [];
const calls = [];
global.fetch = async (url, opts = {}) => {
  const call = { url, method: opts.method || 'GET' };
  if (opts.body !== undefined) call.body = JSON.parse(opts.body);
  calls.push(call);
  const item = responses.shift();
  if (!item) throw new Error('unexpected fetch ' + url);
  return { ok: item.ok !== false, json: async () => item.body };
};
eval(process.argv[2]);
"""


def run_harness(script: str) -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the protocol proposal flow"
    harness = HARNESS_PREFIX + script
    result = subprocess.run(
        [node, "-e", harness, PROTOCOL.read_text(encoding="utf-8"), SAVEBAR.read_text(encoding="utf-8")],
        check=False, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_scripts_request_proposal_render_fields_and_send_timestamp_as_text() -> None:
    protocol = PROTOCOL.read_text(encoding="utf-8")
    savebar = SAVEBAR.read_text(encoding="utf-8")
    for source in (protocol, savebar):
        assert "innerHTML" not in source
        assert "insertAdjacentHTML" not in source
    assert "/api/protocol/proposal" in protocol
    for field in ("justification", "evidence_refs", "proposed_by", "timestamp", "stale"):
        assert field in protocol
    assert '"Review"' in protocol
    assert "proposal-banner" in protocol
    assert "proposal.justification" in protocol
    assert "textContent" in protocol
    assert "state.proposalTimestamp" in savebar
    assert "body.timestamp" in savebar
    assert "proposalReviewed" in savebar


def test_review_loads_edits_preview_save_carries_timestamp_and_banner_clears() -> None:
    run_harness(r"""
const proposal = {
  edits: [{ section: 'execution', field: 'max_recovery_depth', value: 5 }],
  etag: 'etag-1',
  justification: 'Keep <b>this</b> plain & safe.',
  evidence_refs: ['t_123', 'audit-42'],
  proposed_by: 'agent',
  timestamp: '2026-12-20T10:00:00+00:00',
  stale: false,
};
(async () => {
  responses.push({ body: base });
  responses.push({ body: proposal });
  await window.snodoViews.protocol(root);
  assert.deepEqual(calls[0], { url: '/api/protocol?project=demo', method: 'GET' });
  assert.deepEqual(calls[1], { url: '/api/protocol/proposal?project=demo', method: 'GET' });
  const banner = find(root, (node) => (node.className || '').split(' ').includes('proposal-banner'));
  assert.ok(banner);
  const bannerText = text(banner);
  assert.ok(bannerText.includes(proposal.justification));
  assert.ok(bannerText.includes('t_123'));
  assert.ok(bannerText.includes('audit-42'));
  assert.ok(bannerText.includes('agent'));
  assert.ok(bannerText.includes(proposal.timestamp));
  const justification = find(banner, (node) => (node.className || '').split(' ').includes('justification'));
  assert.equal(justification.textContent, proposal.justification);
  assert.equal(justification.children.length, 0);
  const review = find(banner, (node) => node.tagName === 'button' && node.textContent === 'Review');
  assert.ok(review);

  responses.push({ body: { diff: '--- old\n+++ new\n@@ -1 +1 @@\n-old\n+new\n', changes: [{}], valid: true, rules: [] } });
  await review.click();
  assert.deepEqual(calls[2], {
    url: '/api/protocol/preview', method: 'POST',
    body: { project: 'demo', etag: 'etag-1', edits: proposal.edits },
  });
  assert.equal(api.state.scalars['execution.max_recovery_depth'], 5);
  const overlay = find(root, (node) => node.className === 'diff show');
  assert.ok(overlay);
  assert.ok(find(overlay, (node) => node.textContent === 'Review changes'));

  const saved = {
    ...base, etag: 'etag-2', page_token: 'token-2',
    execution: { ...base.execution, max_recovery_depth: 5 },
    backup: 'protocol.yml.bak-20261220T100000Z',
  };
  responses.push({ body: saved });
  await find(overlay, (node) => node.tagName === 'button' && node.textContent === 'Write file').click();
  assert.deepEqual(calls[3], {
    url: '/api/protocol/save', method: 'POST',
    body: {
      project: 'demo', etag: 'etag-1', page_token: 'token-1',
      edits: proposal.edits, timestamp: proposal.timestamp,
    },
  });
  assert.equal(find(root, (node) => (node.className || '').split(' ').includes('proposal-banner')), null);
  assert.equal(text(root).includes('Pending proposal'), false);
  assert.equal(api.state.data.etag, 'etag-2');
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")


def test_stale_proposal_has_no_review_and_no_proposal_keeps_view_as_before() -> None:
    run_harness(r"""
(async () => {
  const stale = {
    edits: [{ section: 'execution', field: 'max_recovery_depth', value: 5 }],
    etag: 'etag-1',
    justification: 'Old suggestion.',
    evidence_refs: ['t_123'],
    proposed_by: 'agent',
    timestamp: '2026-12-20T10:00:00+00:00',
    stale: true,
  };
  responses.push({ body: base });
  responses.push({ body: stale });
  await window.snodoViews.protocol(root);
  const banner = find(root, (node) => (node.className || '').split(' ').includes('proposal-banner'));
  assert.ok(banner);
  assert.ok(text(banner).includes('stale'));
  assert.equal(find(banner, (node) => node.tagName === 'button' && node.textContent === 'Review'), null);
  assert.equal(calls.length, 2);

  api.state.loaded = false;
  responses.push({ body: base });
  responses.push({ body: null });
  await window.snodoViews.protocol(root);
  assert.equal(find(root, (node) => (node.className || '').split(' ').includes('proposal-banner')), null);
  assert.equal(text(root).includes('Pending proposal'), false);
  assert.equal(find(root, (node) => node.tagName === 'button' && node.textContent === 'Review'), null);
})().catch((error) => { console.error(error); process.exitCode = 1; });
""")
