"""Contract and keyboard checks for the plan stage modal."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-modal.js"
DURATION_SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-duration.js"
STYLE = Path(__file__).parents[2] / "snodo/web/static/plan.css"


def test_script_contract():
    source = SCRIPT.read_text()
    for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML"):
        assert forbidden not in source
    assert not re.search(r"(?:https?:)?//|url\s*\(", source, re.IGNORECASE)
    for required in ("window.snodoPlan.modal = { create }", "Escape", '"role"', '"aria-modal"', "textContent"):
        assert required in source


def test_modal_in_node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    harness = r"""
    const assert = require('assert');
    class Element {
      constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.listeners = {}; }
      append(...children) { for (const child of children) { this.children.push(child); child.parent = this; } }
      replaceChildren(...children) { this.children = []; this.append(...children); }
      setAttribute(key, value) { this.attributes[key] = value; }
      addEventListener(name, callback) { this.listeners[name] = callback; }
      remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); }
      focus() { document.activeElement = this; }
      fire(name, event = {}) { this.listeners[name](event); }
    }
    const listeners = {};
    global.document = {body: new Element('body'), createElement: tag => new Element(tag),
      addEventListener: (name, fn) => { listeners[name] = fn; },
      removeEventListener: name => { delete listeners[name]; }};
    global.window = {snodoPlan: {existing: true}};
    eval(process.argv[1]);
    const trigger = new Element('button'); trigger.focus();
    const modal = window.snodoPlan.modal.create();
    modal.open('Initial');
    const backdrop = document.body.children[0], dialog = backdrop.children[0];
    const [header, body] = dialog.children, [heading, button] = header.children;
    assert.strictEqual(dialog.attributes.role, 'dialog');
    assert.strictEqual(dialog.attributes['aria-modal'], 'true');
    assert.strictEqual(dialog.attributes['aria-labelledby'], heading.id);
    assert.strictEqual(document.activeElement, button);
    assert.strictEqual(body.children[0].textContent, 'Loading…');
    modal.open('Again'); assert.strictEqual(document.body.children.length, 1);
    modal.show({title: '<stage>', kind: 'task', events: [
      {t: 2, type: 'second', validators: ['v'], branch: 'branch', merge_sha: 'abc'},
      {t: 1, type: 'first', phase: 'p', outcome: 'ok'}],
      log: {source: 'audit', text: '<unsafe>', truncated: true}});
    assert.strictEqual(heading.textContent, '<stage>');
    assert.match(body.children[1].children[0].textContent, /first/);
    assert.match(body.children[1].children[1].textContent, /merge_sha: abc/);
    assert.strictEqual(body.children[3].textContent, '<unsafe>');
    assert.match(body.children[4].textContent, /cut to its last part/);
    modal.show({title: 'No log', events: [], log: null, note: 'Unavailable'});
    assert.strictEqual(body.children[1].textContent, 'Unavailable');
    modal.fail('Failed'); assert.strictEqual(body.children[0].textContent, 'Failed');
    let prevented = false;
    listeners.keydown({key: 'Tab', shiftKey: true, preventDefault: () => { prevented = true; }});
    assert(prevented); assert.strictEqual(document.activeElement, button);
    listeners.keydown({key: 'Escape', preventDefault: () => {}});
    assert.strictEqual(document.body.children.length, 0); assert.strictEqual(document.activeElement, trigger);
    modal.open('Backdrop');
    document.body.children[0].fire('click', {target: document.body.children[0]});
    assert.strictEqual(document.activeElement, trigger);
    modal.open('Button'); document.body.children[0].children[0].children[0].children[1].fire('click');
    assert.strictEqual(document.body.children.length, 0);
    modal.close(); modal.show({}); modal.fail('ignored');
    """
    subprocess.run([node, "-e", harness, SCRIPT.read_text()], check=True, text=True)


def test_agent_detail_modal_in_node():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not installed")
    harness = r"""
    const assert = require('assert');
    class Element {
      constructor(tag) { this.tag = tag; this.children = []; this.attributes = {}; this.listeners = {}; this.className = ''; }
      append(...children) { for (const child of children) { this.children.push(child); child.parent = this; } }
      replaceChildren(...children) { this.children = []; this.append(...children); }
      setAttribute(key, value) { this.attributes[key] = value; }
      addEventListener(name, callback) { this.listeners[name] = callback; }
      remove() { this.parent.children.splice(this.parent.children.indexOf(this), 1); }
      focus() { document.activeElement = this; }
      fire(name, event = {}) { this.listeners[name](event); }
    }
    function textOf(node) {
      let out = typeof node.textContent === 'string' ? node.textContent : '';
      for (const child of node.children || []) out += textOf(child);
      return out;
    }
    function findByClass(node, name, found = []) {
      if (String(node.className || '').split(/\s+/).includes(name)) found.push(node);
      for (const child of node.children || []) findByClass(child, name, found);
      return found;
    }
    function findByTag(node, tag, found = []) {
      if (node.tag === tag) found.push(node);
      for (const child of node.children || []) findByTag(child, tag, found);
      return found;
    }
    global.document = {body: new Element('body'), createElement: tag => new Element(tag),
      addEventListener: () => {}, removeEventListener: () => {}};
    global.window = {snodoPlan: {existing: true}};
    eval(process.argv[1]);
    eval(process.argv[2]);
    const modal = window.snodoPlan.modal.create();
    modal.open('Agent');
    const body = document.body.children[0].children[0].children[1];

    const validatorLog = {source: 'audit', text: 'validator log', truncated: false};
    modal.show({title: 'Agent a — security', kind: 'agent', events: [{t: 10, type: 'validate'}],
      agent_detail: {
        role: 'validator', model: 'validator-model', duration_seconds: 42,
        runs: [{
          t: 1700000000, phase: 'post_execute', outcome: 'warn',
          severity: 'warn', severity_original: 'blocker', justification: 'looks good',
          reused: true, justification_truncated: false,
        }],
      },
      log: validatorLog});
    let text = textOf(body);
    assert.match(text, /Role: validator/);
    assert.match(text, /Model: validator-model/);
    assert.match(text, /Outcome: warn/);
    assert.match(text, /looks good/);
    assert.match(text, /Task time: 42 s/);
    assert.match(text, /Original severity: blocker/);
    assert.match(text, /Reused verdict/);
    assert.strictEqual(findByClass(body, 'plan-modal-events').length, 0);
    const severity = findByClass(body, 'plan-modal-severity');
    assert.strictEqual(severity.length, 1);
    assert.strictEqual(severity[0].textContent, 'warn');
    assert.ok(severity[0].className.includes('plan-modal-severity-warn'));
    assert.match(textOf(body), /Log source: audit/);
    assert.strictEqual(findByClass(body, 'plan-modal-log')[0].textContent, 'validator log');

    modal.show({title: 'Agent a — coder', kind: 'agent', events: [{t: 10, type: 'dispatch'}],
      agent_detail: {
        role: 'coder', model: 'coder-model', duration_seconds: null,
        runs: [{t: 1700000000, phase: 'execute', outcome: 'pass'}],
      },
      log: {source: 'job', text: 'coder log', truncated: false}});
    text = textOf(body);
    assert.match(text, /Role: coder/);
    assert.match(text, /Model: coder-model/);
    assert.match(text, /Outcome: pass/);
    assert.match(text, /coder log/);
    assert.doesNotMatch(text, /Justification/);
    assert.doesNotMatch(text, /Task time:/);
    assert.strictEqual(findByClass(body, 'plan-modal-severity').length, 0);

    modal.show({title: 'Many runs', kind: 'agent', events: [],
      agent_detail: {
        role: 'validator', model: 'm', duration_seconds: 90,
        runs: [
          {t: 1700000000, phase: 'pre_execute', outcome: 'pass', severity: 'pass',
           justification: 'first check', reused: false, justification_truncated: false},
          {t: 1700000100, phase: 'mid_execute', outcome: 'pass', severity: 'pass',
           justification: 'second check', reused: null, justification_truncated: false},
          {t: 1700000200, phase: 'post_execute', outcome: 'warn', severity: 'warn',
           justification: 'latest check', reused: null, justification_truncated: false},
        ],
      }});
    text = textOf(body);
    assert.match(text, /Earlier runs/);
    const earlier = findByClass(body, 'plan-modal-runs');
    assert.strictEqual(earlier.length, 1);
    assert.strictEqual(earlier[0].children.length, 2);
    assert.match(textOf(earlier[0]), /pre_execute/);
    assert.match(textOf(earlier[0]), /first check/);
    assert.match(textOf(earlier[0]), /second check/);
    assert.match(text, /latest check/);
    assert.match(text, /Task time: 2 min/);
    assert.doesNotMatch(textOf(earlier[0]), /latest check/);

    modal.show({title: 'Nulls', kind: 'agent', events: [],
      agent_detail: {
        role: null, model: null, duration_seconds: null,
        runs: [{t: null, phase: null, outcome: null, severity: null,
                severity_original: null, justification: null, reused: null,
                justification_truncated: false}],
      },
      log: null, note: 'Unavailable'});
    text = textOf(body);
    assert.strictEqual(text, 'Unavailable');
    assert.doesNotMatch(text, /null/);
    assert.doesNotMatch(text, /Role:/);
    assert.doesNotMatch(text, /Task time:/);

    modal.show({title: 'Partial nulls', kind: 'agent', events: [],
      agent_detail: {
        role: 'validator', model: null, duration_seconds: null,
        runs: [{t: null, phase: null, outcome: 'pass', severity: null,
                justification: null, reused: null, justification_truncated: false}],
      }});
    text = textOf(body);
    assert.match(text, /Role: validator/);
    assert.match(text, /Outcome: pass/);
    assert.doesNotMatch(text, /Model:/);
    assert.doesNotMatch(text, /Justification/);
    assert.doesNotMatch(text, /Task time:/);
    assert.strictEqual(findByClass(body, 'plan-modal-severity').length, 0);

    const markup = '<img src=x onerror="alert(1)"><b>bold</b>';
    modal.show({title: 'Markup', kind: 'agent', events: [],
      agent_detail: {
        role: 'validator', model: 'm', duration_seconds: 5,
        runs: [{t: 1700000000, phase: 'post_execute', outcome: 'blocker',
                severity: 'blocker', justification: markup, reused: null,
                justification_truncated: true}],
      }});
    text = textOf(body);
    assert.ok(text.includes(markup));
    assert.match(text, /Justification was cut/);
    assert.strictEqual(findByTag(body, 'img').length, 0);
    assert.strictEqual(findByTag(body, 'b').length, 0);
    const justification = findByClass(body, 'plan-modal-justification');
    assert.strictEqual(justification.length, 1);
    assert.strictEqual(justification[0].textContent, markup);
    assert.ok(findByClass(body, 'plan-modal-severity')[0].className.includes('plan-modal-severity-fail'));

    modal.show({title: 'Fallback', kind: 'agent', events: [{t: 1, type: 'dispatch'}],
      agent_detail: null,
      log: {source: 'audit', text: 'fallback log', truncated: false}});
    assert.strictEqual(findByClass(body, 'plan-modal-agent').length, 0);
    assert.strictEqual(body.children[0].textContent, 'Kind: agent');
    assert.match(body.children[1].children[0].textContent, /dispatch/);
    assert.strictEqual(body.children[3].textContent, 'fallback log');

    modal.show({title: 'Absent', kind: 'agent', events: [{t: 1, type: 'dispatch'}]});
    assert.strictEqual(findByClass(body, 'plan-modal-agent').length, 0);
    assert.strictEqual(body.children[0].textContent, 'Kind: agent');
    assert.match(body.children[1].children[0].textContent, /dispatch/);
    modal.close();
    """
    subprocess.run(
        [node, "-e", harness, SCRIPT.read_text(), DURATION_SCRIPT.read_text()],
        check=True,
        text=True,
    )


def test_agent_styles_use_existing_theme_variables():
    style = STYLE.read_text()
    for name, variable in (
        ("plan-modal-severity-pass", "--plan-pass"),
        ("plan-modal-severity-warn", "--plan-warn"),
        ("plan-modal-severity-fail", "--plan-fail"),
    ):
        assert re.search(rf"\.{name}\s*\{{[^}}]*color:\s*var\({re.escape(variable)}\)", style)
    assert re.search(r"\.plan-modal-body\s*\{[^}]*overflow:\s*auto", style)
