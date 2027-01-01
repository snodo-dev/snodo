"""One walk through the getting-started page with the real app and scripts.

The test starts the real dashboard application with an empty temporary home
and stand-in models.  At each step it reads the real ``GET /api/start`` view,
draws the step's panel with the real static JavaScript under Node, presses the
button in that panel, and sends the resulting write (path and body) to the
real app.  It goes on to the last step with one starter project, one connected
stand-in agent and one first-task job folder.  One run uses models that answer
at once; the other makes one model fail and picks a replacement.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from snodo.config import ConfigManager
from snodo.start import models_step, stored_key
from snodo.start.model_probe import ProbeResult
from snodo.start.models_step import ModelChoice
from snodo.web import app as dashboard_app


ROOT = Path(__file__).parents[2]
NODE = shutil.which("node")
STATIC = ROOT / "snodo" / "web" / "static"
SOURCES = [
    STATIC / "start-parts.js",
    STATIC / "start-models.js",
    STATIC / "start-project.js",
    STATIC / "start-agent.js",
    STATIC / "start.js",
]

pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")

SECRET = "nvapi-stand-in-not-a-real-key-1234567890"
OLD_MODEL = "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"
NEW_MODEL = "nvidia/nvidia/nemotron-3.5-lightning-30b-a3b"


NODE_HARNESS = r"""
const readline = require('node:readline');

class E {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.className = '';
    this.textContent = '';
    this.type = '';
    this.value = '';
    this.checked = false;
    this.selected = false;
    this.href = '';
    this.disabled = false;
    this.focused = false;
    this.hidden = false;
    this.id = '';
    this.style = {};
    this.dataset = {};
    this.listeners = {};
    this.attrs = {};
  }
  append(...nodes) { this.children.push(...nodes); }
  appendChild(node) { this.children.push(node); return node; }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  addEventListener(name, fn) {
    if (!this.listeners[name]) this.listeners[name] = [];
    this.listeners[name].push(fn);
  }
  dispatch(name, event) {
    const list = this.listeners[name] || [];
    const ev = event || { type: name, target: this };
    for (const fn of list.slice()) fn(ev);
  }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return this.attrs[name]; }
  focus() {
    this.focused = true;
    global.document.activeElement = this;
    this.dispatch('focus', { type: 'focus', target: this });
  }
  click() {
    if (this.disabled) return undefined;
    const event = {
      type: 'click',
      target: this,
      defaultPrevented: false,
      preventDefault() { this.defaultPrevented = true; },
    };
    if (this.tagName === 'input' && this.type === 'checkbox') {
      this.checked = !this.checked;
    }
    this.dispatch('click', event);
    if (this.tagName === 'input' && this.type === 'checkbox') {
      this.dispatch('input', { type: 'input', target: this });
      this.dispatch('change', { type: 'change', target: this });
    }
    return event;
  }
}

const textNode = (text) => {
  const node = new E('#text');
  node.textContent = String(text);
  return node;
};
const documentEvents = {};
const windowEvents = {};
const makeEvents = (store) => (name, fn) => {
  if (!store[name]) store[name] = [];
  store[name].push(fn);
};
const selection = {
  ranges: [],
  removeAllRanges() { this.ranges = []; },
  addRange(range) { this.ranges.push(range); },
};
global.document = {
  activeElement: null,
  hidden: false,
  visibilityState: 'visible',
  head: new E('head'),
  body: new E('body'),
  documentElement: new E('html'),
  createElement: (tag) => new E(tag),
  createTextNode: (text) => textNode(text),
  createDocumentFragment: () => new E('#fragment'),
  createRange: () => ({ selectNodeContents() {}, selectNode() {} }),
  getSelection: () => selection,
  addEventListener: makeEvents(documentEvents),
};
global.window = {
  snodoViews: {},
  snodoStart: {},
  location: { hash: '#/start' },
  getSelection: () => selection,
  addEventListener: makeEvents(windowEvents),
};
Object.defineProperty(global, 'navigator', {
  value: { clipboard: { writeText: async () => {} } },
  configurable: true,
  writable: true,
});

const timers = [];
let nextTimerId = 1;
global.setTimeout = (fn, ms) => {
  const id = nextTimerId;
  nextTimerId += 1;
  timers.push({ id, fn, ms, cleared: false });
  return id;
};
global.clearTimeout = (id) => {
  const found = timers.find((timer) => timer.id === id);
  if (found) found.cleared = true;
};

for (let index = 1; index < process.argv.length; index += 1) {
  eval(process.argv[index]);
}

const container = new E('section');
container.id = 'view-start';

let fetchSeq = 0;
const pending = new Map();
const send = (value) => process.stdout.write(JSON.stringify(value) + '\n');

global.fetch = (url, options = {}) => {
  const id = ++fetchSeq;
  const rawBody = options && options.body ? String(options.body) : null;
  let parsed = null;
  if (rawBody) {
    try { parsed = JSON.parse(rawBody); } catch (_) { parsed = null; }
  }
  const call = {
    type: 'fetch',
    id,
    url: String(url),
    method: String((options && options.method) || 'GET').toUpperCase(),
    rawBody,
    body: parsed,
  };
  send(call);
  let done;
  const settled = new Promise((resolve) => { done = resolve; });
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject, done, settled });
  });
};

function answerFetch(message) {
  const entry = pending.get(message.id);
  if (!entry) return;
  pending.delete(message.id);
  if (message.error) {
    entry.reject(new Error(String(message.error)));
  } else {
    const status = Number(message.status || 200);
    const body = message.body === undefined ? null : message.body;
    entry.resolve({
      ok: status >= 200 && status < 300,
      status,
      json: async () => body,
    });
  }
  entry.done();
}

const all = (node) => [node, ...((node.children || []).flatMap(all))];
const text = (node) =>
  String(node.textContent || '') + (node.children || []).map(text).join('');
const hasClass = (node, className) =>
  String((node && node.className) || '').split(/\s+/).includes(className);

async function flush() {
  for (let index = 0; index < 12; index += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

async function settle() {
  for (let round = 0; round < 80; round += 1) {
    await flush();
    if (pending.size === 0) return;
    const entries = Array.from(pending.values());
    await Promise.race(entries.map((entry) => entry.settled));
  }
  throw new Error('the page did not settle');
}

function summary() {
  const nodes = all(container);
  const buttons = nodes
    .filter((node) => node.tagName === 'button')
    .map((node, index) => ({
      index,
      text: text(node),
      className: String(node.className || ''),
      disabled: Boolean(node.disabled),
      attrs: node.attrs || {},
    }));
  const inputs = nodes
    .filter((node) => node.tagName === 'input')
    .map((node, index) => ({
      index,
      type: node.type,
      value: String(node.value || ''),
      checked: Boolean(node.checked),
      className: String(node.className || ''),
      attrs: node.attrs || {},
    }));
  const selects = nodes
    .filter((node) => node.tagName === 'select')
    .map((node, index) => ({
      index,
      value: String(node.value || ''),
      className: String(node.className || ''),
      options: (node.children || [])
        .filter((child) => child.tagName === 'option')
        .map((option) => ({
          value: String(option.value || option.attrs.value || ''),
          text: text(option),
          selected: Boolean(option.selected),
        })),
    }));
  const heading = nodes.find((node) => hasClass(node, 'start-heading-title'));
  const currentNav = nodes.find(
    (node) =>
      node.tagName === 'button' &&
      hasClass(node, 'start-step') &&
      node.attrs['aria-current'] === 'step',
  );
  const errors = nodes
    .filter((node) => hasClass(node, 'start-error') || node.attrs.role === 'alert')
    .map((node) => text(node));
  return {
    heading: heading ? text(heading) : null,
    stepText: currentNav ? text(currentNav) : null,
    text: text(container),
    buttons,
    inputs,
    selects,
    errors,
  };
}

function matches(node, find) {
  if (!find) return true;
  if (find.tag && node.tagName !== find.tag) return false;
  if (find.className && !hasClass(node, find.className)) return false;
  if (find.type && String(node.type) !== find.type) return false;
  if (find.attr) {
    for (const [name, value] of Object.entries(find.attr)) {
      if (String(node.attrs[name]) !== String(value)) return false;
    }
  }
  if (find.text !== undefined) {
    const value = text(node).trim();
    if (find.exact === true) {
      if (value !== find.text) return false;
    } else if (!value.includes(find.text)) {
      return false;
    }
  }
  return true;
}

function findNode(find) {
  const nodes = all(container);
  const matchesAll = nodes.filter((node) =>
    node !== container &&
    node.tagName !== '#text' &&
    matches(node, find)
  );
  if (find && find.nth !== undefined) return matchesAll[find.nth] || null;
  return matchesAll[0] || null;
}

async function handleCommand(message) {
  const command = message.cmd;
  if (command === 'render') {
    await window.snodoViews.start(container);
    await settle();
    return summary();
  }
  if (command === 'click') {
    const node = findNode(message.find);
    if (!node) {
      throw new Error('no node matches ' + JSON.stringify(message.find) + '\n' + JSON.stringify(summary()));
    }
    node.click();
    await settle();
    return summary();
  }
  if (command === 'select') {
    const node = findNode(message.find);
    if (!node) {
      throw new Error('no select matches ' + JSON.stringify(message.find));
    }
    const options = (node.children || []).filter((child) => child.tagName === 'option');
    const wanted = String(message.value);
    if (!options.some((option) => String(option.value) === wanted)) {
      throw new Error('no option ' + wanted + ' in ' + JSON.stringify(options.map((o) => o.value)));
    }
    node.value = wanted;
    options.forEach((option) => {
      option.selected = String(option.value) === wanted;
    });
    node.dispatch('change', { type: 'change', target: node });
    await settle();
    return summary();
  }
  if (command === 'summary') {
    return summary();
  }
  throw new Error('unknown command ' + command);
}

const lines = readline.createInterface({ input: process.stdin });
let chain = Promise.resolve();
lines.on('line', (line) => {
  const message = JSON.parse(line);
  if (message.type === 'fetch_result') {
    answerFetch(message);
    return;
  }
  chain = chain.then(async () => {
    try {
      const result = await handleCommand(message);
      send({ type: 'response', id: message.id, result });
    } catch (error) {
      send({
        type: 'response',
        id: message.id,
        error: String((error && error.stack) || error),
      });
    }
  });
});
"""


class NodePage:
    """A small Node-side page that asks Python for every fetch."""

    def __init__(self, client: TestClient) -> None:
        assert NODE is not None
        self.client = client
        self.requests: list[dict] = []
        self._seq = 0
        self.proc = subprocess.Popen(
            [NODE, "-e", NODE_HARNESS, *[path.read_text(encoding="utf-8") for path in SOURCES]],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except Exception:
                pass
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)

    def _handle_fetch(self, message: dict) -> None:
        url = message["url"]
        method = message["method"]
        raw_body = message.get("rawBody")
        parsed = message.get("body")
        self.requests.append({
            "method": method,
            "url": url,
            "body": parsed,
            "raw": raw_body,
        })
        if method == "GET":
            response = self.client.get(url)
        else:
            response = self.client.post(
                url,
                content=raw_body or "null",
                headers={"content-type": "application/json", "accept": "application/json"},
            )
        try:
            body = response.json()
        except Exception:
            body = None
        frame = {
            "type": "fetch_result",
            "id": message["id"],
            "status": response.status_code,
            "ok": 200 <= response.status_code < 300,
            "body": body,
        }
        self.proc.stdin.write(json.dumps(frame) + "\n")
        self.proc.stdin.flush()

    def command(self, cmd: str, **fields):
        self._seq += 1
        request_id = self._seq
        payload = {"cmd": cmd, "id": request_id, **fields}
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                stderr = self.proc.stderr.read() if self.proc.stderr else ""
                raise AssertionError(f"Node page ended early: {stderr}")
            message = json.loads(line)
            if message.get("type") == "fetch":
                self._handle_fetch(message)
                continue
            assert message.get("type") == "response"
            assert message.get("id") == request_id
            if message.get("error"):
                raise AssertionError(message["error"])
            return message["result"]

    def render(self):
        return self.command("render")

    def click(self, **find):
        return self.command("click", find=find)

    def select(self, value: str, **find):
        return self.command("select", find=find, value=value)


@pytest.fixture
def env(tmp_path, monkeypatch):
    snodo_home = tmp_path / "snodo-home"
    user_home = tmp_path / "user-home"
    user_home.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(snodo_home))
    monkeypatch.setenv("HOME", str(user_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(user_home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(user_home / ".gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for variable in (
        "CODEX_HOME",
        "CLAUDE_CONFIG_DIR",
        "COPILOT_HOME",
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_NAME",
        "GIT_COMMITTER_EMAIL",
        "EMAIL",
        "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "NVIDIA_API_KEY",
        "GEMINI_API_KEY",
        "CLOUDFLARE_API_KEY",
        "DEEPSEEK_API_KEY",
    ):
        monkeypatch.delenv(variable, raising=False)
    return {
        "tmp": tmp_path,
        "home": user_home,
        "snodo_home": snodo_home,
    }


def _configure_identity(home: Path) -> None:
    for key, value in (("user.name", "Test Person"), ("user.email", "test@example.com")):
        subprocess.run(
            ["git", "config", "--global", key, value],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )


def _choices() -> tuple[ModelChoice, ...]:
    return (
        ModelChoice(
            id="nvidia/nemotron-3.5-super-vl-120b-a12b",
            model=OLD_MODEL,
            name="nemotron-3.5-super-vl-120b-a12b",
            provider="nvidia",
            tools=True,
            context_window=128000,
        ),
        ModelChoice(
            id="nvidia/nemotron-3.5-lightning-30b-a3b",
            model=NEW_MODEL,
            name="nemotron-3.5-lightning-30b-a3b",
            provider="nvidia",
            tools=True,
            context_window=128000,
        ),
    )


def _install_stand_in_models(monkeypatch, *, failing: bool) -> None:
    from snodo.cli.commands import models_check, models_cmd

    monkeypatch.setattr(
        models_step,
        "configured_model_choices",
        lambda home=None: _choices(),
    )

    def stand_in_probe(model, *, key="", timeout=None, completion_fn=None):
        assert model in (OLD_MODEL, NEW_MODEL)
        assert key == SECRET
        return ProbeResult(model, True, 0.01, got_answer=True)

    monkeypatch.setattr(stored_key, "probe_model", stand_in_probe)

    def stand_in_canary(model, completion_fn=None, role="validator"):
        if failing and model == OLD_MODEL and role == "validator":
            raise RuntimeError("the stand-in model did not answer")
        return None

    monkeypatch.setattr(models_cmd, "_run_canary_call", stand_in_canary)
    monkeypatch.setattr(models_check, "_check_jev_selection", lambda: None)


def _wait_work_done(app, timeout: float = 30.0) -> None:
    work = getattr(app.state, "start_work", None)
    if work is None:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        view = work.view()
        if view is None or not view.get("running"):
            return
        time.sleep(0.01)
    raise AssertionError(f"Timed out after {timeout}s waiting for start work to finish: {work.view()!r}")


VIEW_SECTIONS = {
    "steps",
    "current",
    "access",
    "models",
    "starters",
    "project",
    "rules",
    "agents",
    "texts",
    "cloud",
    "page_token",
    "work",
    "arrived",
    "home",
}


def _assert_row_keys(rows: list, expected: set[str], name: str) -> None:
    assert isinstance(rows, list), name
    for row in rows:
        assert isinstance(row, dict), (name, row)
        assert set(row) == expected, (name, row)


def _assert_view_shape(data: dict) -> None:
    """Hold the real view to the shape its docstring and the scripts rely on.

    Renaming a field built in ``start_view.py`` changes one of these key sets,
    so the walk fails even where a script would quietly render a fallback.
    """
    assert set(data) == VIEW_SECTIONS, sorted(set(data) ^ VIEW_SECTIONS)
    steps = data["steps"]
    _assert_row_keys(
        steps,
        {"id", "title", "done", "fact", "missing", "commands"},
        "steps",
    )
    assert steps, "the view always lists the six steps"
    access = data["access"]
    assert set(access) == {"free", "other", "stored"}
    _assert_row_keys(access["free"], {"name", "label", "key_url", "limits"}, "access.free")
    assert all(isinstance(item, str) for item in access["other"])
    assert all(isinstance(item, str) for item in access["stored"])
    models = data["models"]
    assert set(models) == {"roles", "chosen", "answered_before"}
    _assert_row_keys(models["roles"], {"role", "label", "model"}, "models.roles")
    _assert_row_keys(data["starters"], {"id", "summary", "folder"}, "starters")
    assert data["starters"], "the view always lists the shipped starters"
    project = data["project"]
    if project is not None:
        assert set(project) == {"path", "starter", "checks"}
        _assert_row_keys(project["checks"], {"sentence", "ok", "commands"}, "project.checks")
        for check in project["checks"]:
            assert isinstance(check["ok"], bool)
            assert all(isinstance(item, str) for item in check["commands"])
    rules = data["rules"]
    if rules is not None:
        assert set(rules) == {
            "test_command",
            "test_command_editable",
            "trust_warning",
            "set_up",
        }
    _assert_row_keys(
        data["agents"],
        {"name", "state", "start_command"},
        "agents",
    )
    texts = data["texts"]
    if texts is not None:
        assert set(texts) == {"first", "second"}
    assert set(data["cloud"]) == {"on", "declined"}
    assert isinstance(data["page_token"], str)
    assert isinstance(data["home"], str)


def _step(data: dict, step_id: str) -> dict:
    return next(item for item in data["steps"] if item["id"] == step_id)


def _writes(page: NodePage) -> list[dict]:
    return [item for item in page.requests if item["method"] == "POST"]


def _wait_render(page: NodePage, app, *, previous_writes: int = 0):
    """Render and let a background action the panel started finish."""
    result = page.render()
    _wait_work_done(app)
    if len(_writes(page)) > previous_writes:
        # The panel or the route started work; a fresh read shows its result.
        result = page.render()
        _wait_work_done(app)
    return result


def _render_step(page: NodePage, app, data: dict, title: str):
    """Make sure the page is on the named step, then return its summary."""
    page.render()
    _wait_work_done(app)
    summary = page.render()
    if summary["stepText"] and title in summary["stepText"]:
        return summary
    # A step that became done can still be opened from the step list.
    summary = page.click(
        tag="button",
        className="start-step",
        text=title,
    )
    return summary


@pytest.mark.parametrize("failing", [False, True], ids=["answers", "replaced"])
def test_one_run_through_the_getting_started_page(env, monkeypatch, failing):
    started = time.monotonic()
    _configure_identity(env["home"])
    _install_stand_in_models(monkeypatch, failing=failing)
    application = dashboard_app.create_app([])

    with TestClient(application, base_url="http://localhost") as client:
        page = NodePage(client)
        try:
            # 1. Model access, starting from an empty home.
            first = client.get("/api/start").json()
            _assert_view_shape(first)
            assert first["current"] == "model_access"
            assert _step(first, "model_access")["done"] is False
            assert not env["snodo_home"].exists()
            assert not (env["home"] / ".cursor").exists()
            summary = page.render()
            assert summary["heading"] == "Get snodo ready"
            assert summary["errors"] == []
            summary = page.click(tag="button", text="NVIDIA", exact=True)
            assert "Add your NVIDIA key" in summary["heading"]
            # The key is typed in the terminal, never in the page.
            ConfigManager(config_dir=env["snodo_home"]).add_key("nvidia", SECRET)

            # Fresh data shows Model access done.  The page goes on to Models
            # and uses the stored key, then checks the saved models, without a
            # button being pressed.
            after_key = client.get("/api/start").json()
            _assert_view_shape(after_key)
            assert _step(after_key, "model_access")["done"] is True
            assert after_key["models"]["chosen"] is False
            assert "nvidia" in after_key["access"]["stored"]

            summary = page.render()
            for _ in range(5):
                _wait_work_done(application)
                summary = page.render()
                if summary["heading"] in ("Your models are ready", "One model didn't answer"):
                    break
            assert summary["heading"] in ("Your models are ready", "One model didn't answer")
            assert summary["errors"] == []
            assert page.requests[-1]["url"] == "/api/start"

            use_key = [
                item for item in _writes(page)
                if item["url"] == "/api/start/models/use-key"
            ]
            assert len(use_key) == 1
            assert use_key[0]["body"]["provider"] == "nvidia"
            assert set(use_key[0]["body"]) == {"provider", "page_token"}
            assert SECRET not in (use_key[0]["raw"] or "")

            check_writes = [
                item for item in _writes(page)
                if item["url"] == "/api/start/models/check"
            ]
            assert len(check_writes) == 1
            assert set(check_writes[0]["body"]) == {"page_token"}

            after_access = client.get("/api/start").json()
            _assert_view_shape(after_access)
            assert _step(after_access, "model_access")["done"] is True
            assert _step(after_access, "models")["done"] is True
            assert after_access["work"]["name"] == "check"
            if not failing:
                assert after_access["work"]["result"]["ok"] is True

            # 2. Models.  Drawing the panel again does not start a second call.
            summary = _render_step(page, application, after_access, "Models")
            _wait_work_done(application)
            summary = page.render()
            _wait_work_done(application)
            assert summary["heading"] in ("Your models are ready", "One model didn't answer")
            assert summary["errors"] == []
            assert len([
                item for item in _writes(page)
                if item["url"] == "/api/start/models/use-key"
            ]) == 1
            assert len([
                item for item in _writes(page)
                if item["url"] == "/api/start/models/check"
            ]) == 1

            if failing:
                assert summary["heading"] == "One model didn't answer"
                assert "Checks the work" in summary["text"]
                assert summary["selects"], summary
                summary = page.select(
                    NEW_MODEL,
                    tag="select",
                    className="start-select",
                )
                summary = page.click(tag="button", text="Use this model", exact=True)
                _wait_work_done(application)
                summary = page.render()
                _wait_work_done(application)
                choose_writes = [
                    item for item in _writes(page)
                    if item["url"] == "/api/start/models/choose"
                ]
                assert len(choose_writes) == 1
                assert choose_writes[0]["body"]["model"] == NEW_MODEL
                assert choose_writes[0]["body"]["roles"] == ["validator"]
                assert set(choose_writes[0]["body"]) == {"model", "roles", "page_token"}
                assert summary["errors"] == []

            after_models = client.get("/api/start").json()
            _assert_view_shape(after_models)
            assert _step(after_models, "model_access")["done"] is True
            assert _step(after_models, "models")["done"] is True
            assert after_models["current"] == "project"
            assert after_models["models"]["answered_before"] is True
            assert summary["heading"] == "Your models are ready"

            # 3. Project: the Models panel stays until its button is pressed,
            # then press the real button that creates the chosen starter.
            summary = page.click(tag="button", text="Choose a project", exact=True)
            assert summary["heading"] == "Pick a project"
            assert any(
                button["text"] == "Create dotgap" for button in summary["buttons"]
            ), summary["buttons"]
            summary = page.click(tag="button", text="Create dotgap", exact=True)
            project_writes = [
                item for item in _writes(page)
                if item["url"] == "/api/start/project/choose"
            ]
            assert len(project_writes) == 1
            body = project_writes[0]["body"]
            assert body["starter"] == "dotgap"
            assert body["folder"] == str(env["home"] / "dotgap")
            assert set(body) == {"folder", "starter", "page_token"}
            assert summary["errors"] == []

            after_project = client.get("/api/start").json()
            _assert_view_shape(after_project)
            assert _step(after_project, "project")["done"] is True
            assert after_project["project"]["starter"] == "dotgap"
            assert after_project["project"]["path"] == str((env["home"] / "dotgap").resolve())
            assert all(check["ok"] for check in after_project["project"]["checks"])
            assert after_project["current"] == "house_rules"
            assert after_project["rules"]["test_command"] == "python3 -m unittest"

            # 4. House rules: tick trust, then press Set up the project.
            summary = _render_step(page, application, after_project, "House rules")
            assert summary["heading"] == "These are the house rules"
            assert "pyproject" not in summary["text"]
            summary = page.click(tag="input", type="checkbox", className="start-trust-input")
            summary = page.click(tag="button", text="Set up the project", exact=True)
            rules_writes = [
                item for item in _writes(page)
                if item["url"] == "/api/start/rules/set-up"
            ]
            assert len(rules_writes) == 1
            assert rules_writes[0]["body"]["trusted"] is True
            assert rules_writes[0]["body"]["test_command"] is None
            assert set(rules_writes[0]["body"]) == {
                "trusted", "test_command", "page_token"
            }
            assert summary["errors"] == []

            # One stand-in agent appears on this computer, only in the
            # temporary home folder.
            cursor = env["home"] / ".cursor"
            cursor.mkdir()
            (cursor / "mcp.json").write_text(
                json.dumps({"theme": "dark", "mcpServers": {}}),
                encoding="utf-8",
            )
            after_rules = client.get("/api/start").json()
            _assert_view_shape(after_rules)
            assert _step(after_rules, "house_rules")["done"] is True
            assert after_rules["rules"]["set_up"] is True
            assert after_rules["current"] == "your_agent"
            project_path = Path(after_rules["project"]["path"])
            assert (project_path / ".snodo" / "protocol.yml").is_file()

            # 5. Your agent: connect the one stand-in agent found.
            summary = _render_step(page, application, after_rules, "Your agent")
            assert summary["heading"] == "Connect the agent you use"
            assert [agent["name"] for agent in after_rules["agents"]] == ["Cursor"]
            assert after_rules["agents"][0]["state"] == "new"
            summary = page.click(tag="button", text="Connect Cursor", exact=True)
            agent_writes = [
                item for item in _writes(page)
                if item["url"] == "/api/start/agents/connect"
            ]
            assert len(agent_writes) == 1
            assert agent_writes[0]["body"]["names"] == ["Cursor"]
            assert set(agent_writes[0]["body"]) == {"names", "page_token"}
            assert summary["errors"] == []
            assert summary["heading"] == "Now ask your agent"

            after_agent = client.get("/api/start").json()
            _assert_view_shape(after_agent)
            assert _step(after_agent, "your_agent")["done"] is True
            assert after_agent["agents"][0]["state"] == "connected"
            assert after_agent["texts"]["first"]
            assert after_agent["texts"]["second"]
            cursor = json.loads((env["home"] / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
            assert cursor["theme"] == "dark"
            assert any(name.startswith("snodo-dotgap-") for name in cursor["mcpServers"])
            assert after_agent["current"] == "watch"

            # The page stayed on Your agent until its Watch it work button is pressed.
            summary = page.render()
            assert summary["heading"] == "Now ask your agent"
            summary = page.click(tag="button", text="Watch it work", exact=True)
            assert summary["heading"] == "Watch it work"

            # 6. Watch it work: decline cloud, then a first-task job arrives.
            assert "Follow your runs from anywhere" in summary["text"]
            summary = page.click(tag="button", text="No, thanks", exact=True)
            cloud_writes = [
                item for item in _writes(page)
                if item["url"] == "/api/start/cloud/decline"
            ]
            assert len(cloud_writes) == 1
            assert cloud_writes[0]["body"] == {"page_token": after_agent["page_token"]}
            assert "Follow your runs from anywhere" not in summary["text"]

            after_decline = client.get("/api/start").json()
            _assert_view_shape(after_decline)
            assert after_decline["cloud"] == {"on": False, "declined": True}
            assert _step(after_decline, "watch")["done"] is False

            job = project_path / ".snodo" / "jobs" / "j_first"
            job.mkdir(parents=True)
            (job / "task.json").write_text(
                json.dumps({
                    "description": "Number headings the way GitHub does. Add tests.",
                    "task_id": "task_first",
                }),
                encoding="utf-8",
            )
            (job / "state.json").write_text(
                json.dumps({"status": "running"}),
                encoding="utf-8",
            )
            (job / "inflight.json").write_text(
                json.dumps({
                    "calls": [{"role": "coder", "started_at": 1.0}],
                }),
                encoding="utf-8",
            )

            final = client.get("/api/start").json()
            _assert_view_shape(final)
            assert _step(final, "watch")["done"] is True
            assert final["arrived"] is not None
            assert final["arrived"]["text"] == "Number headings the way GitHub does. Add tests."
            assert [stage["state"] for stage in final["arrived"]["stages"]] == [
                "done", "now", "later", "later"
            ]
            summary = page.render()
            assert summary["heading"] == "Your first task is running"
            assert "Number headings the way GitHub does. Add tests." in summary["text"]
            assert "Open it in the dashboard" in [
                button["text"] for button in summary["buttons"]
            ]
            assert summary["errors"] == []

            # Every write path came from a script, and each carried the token.
            expected_writes = {
                "/api/start/models/use-key",
                "/api/start/models/check",
                "/api/start/project/choose",
                "/api/start/rules/set-up",
                "/api/start/agents/connect",
                "/api/start/cloud/decline",
            }
            if failing:
                expected_writes.add("/api/start/models/choose")
            assert {item["url"] for item in _writes(page)} == expected_writes
            assert all(
                item["body"]["page_token"] == first["page_token"]
                for item in _writes(page)
            )
        finally:
            page.close()

    elapsed = time.monotonic() - started
    assert elapsed < 60.0, f"the whole walk took {elapsed:.1f} seconds"
