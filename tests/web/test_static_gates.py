from pathlib import Path
import json
import shutil
import subprocess


SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "gates.js"


def test_gates_view_registers_and_fetches_api() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "window.snodoViews.gates" in source
    assert '"/api/gates"' in source


def test_gates_view_offers_windows_and_safe_dom() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "[7, 21, 30]" in source
    assert 'let selectedDays = 21' in source
    assert "innerHTML" not in source
    assert "insertAdjacentHTML" not in source
    assert '"The record"' in source
    assert '"unknown"' in source
    assert "textContent" in source


def test_gates_view_handles_failed_fetch_and_empty_records() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert "catch (_)" in source
    assert "The gates dashboard could not be reached." in source
    assert "No gate send-backs in this window." in source
    assert "No validator send-backs in this window." in source
    assert "No project send-backs in this window." not in source
    assert "Per project" not in source
    assert "by_project" not in source
    assert '["Task", "Project", "What stopped it", "Outcome", "When"]' not in source
    assert 'element("td", record.project || "")' not in source
    assert "sent back no tasks" in source


def test_gates_asks_for_chosen_project_and_days_and_removes_project_comparison() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Gates rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    harness = r"""
class Node {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.attributes = {};
    this.className = "";
    this.textContent = "";
    this.style = { setProperty: (name, value) => { this.style[name] = value; } };
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, callback) { this[name] = callback; }
}
global.document = {
  createElement: (tag) => new Node(tag),
  createDocumentFragment: () => new Node("fragment"),
};
const requested = [];
let chosenProject = "alpha";
const payload = {
  window_days: 21,
  sent_back: 2,
  landed_after_retry: 1,
  by_validator: [{ validator: "tests", count: 2 }],
  by_project: [{ name: "alpha", sent_back: 2, landed_after_retry: 1 }],
  records: [{
    task: "task one",
    project: "alpha",
    validator: "tests",
    outcome: "landed_after_retry",
    when: new Date().toISOString(),
  }],
};
global.fetch = async (url) => {
  requested.push(url);
  return { ok: true, json: async () => payload };
};
global.window = {
  snodoViews: {},
  snodoProject: { query: (values) => `project=${chosenProject}&days=${values.days}` },
};
const source = process.argv[1];
eval(source);
const all = (node) => [node, ...node.children.flatMap(all)];
const container = new Node("main");
(async () => {
  await window.snodoViews.gates(container);
  const nodes = all(container);
  const text = nodes.map((node) => node.textContent).join(" ");
  const table = nodes.find((node) => node.className === "gates-records");
  const tableNodes = all(table);
  const headers = tableNodes.filter((node) => node.tagName === "th").map((node) => node.textContent);
  const rows = tableNodes.filter((node) => node.tagName === "tr").slice(1);
  const cells = rows.flatMap((row) => row.children.map((cell) => cell.textContent));
  const buttons = nodes.filter((node) => node.tagName === "button");
  buttons.find((button) => button.textContent === "7d").click();
  await new Promise((resolve) => setImmediate(resolve));
  chosenProject = "beta";
  await window.snodoViews.gates(container);
  delete window.snodoProject;
  eval(source);
  const fallbackContainer = new Node("main");
  await window.snodoViews.gates(fallbackContainer);
  const fallbackNodes = all(fallbackContainer);
  const fallbackError = fallbackNodes.some((node) => node.textContent === "The gates dashboard could not be reached.");
  console.log(JSON.stringify({
    requested,
    hasPerProject: text.includes("Per project"),
    headers,
    cells,
    fallbackError,
  }));
})();
"""
    result = subprocess.run(
        [node, "-e", harness, source], check=True, capture_output=True, text=True
    )
    rendered = json.loads(result.stdout)
    assert rendered["requested"] == [
        "/api/gates?project=alpha&days=21",
        "/api/gates?project=alpha&days=7",
        "/api/gates?project=beta&days=7",
        "/api/gates?days=21",
    ]
    assert rendered["hasPerProject"] is False
    assert rendered["headers"] == ["Task", "What stopped it", "Outcome", "When"]
    assert rendered["cells"] == ["task one", "tests", "Landed after a retry", "0h"]
    assert rendered["fallbackError"] is False
