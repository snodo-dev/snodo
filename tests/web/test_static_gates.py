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
    assert "No project send-backs in this window." in source
    assert "Per project" in source
    assert "by_project" in source
    assert '["Task", "Project", "What stopped it", "Outcome", "When"]' in source
    assert 'element("td", record.project || "")' in source
    assert "sent back no tasks" in source


def test_gates_shows_per_project_and_project_column_only_when_all_projects_are_chosen_and_keeps_days() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Gates rendering"
    source = SCRIPT.read_text(encoding="utf-8")
    assert "isAll" in source
    harness = r"""
class Node {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.attributes = {};
    this.className = "";
    this.textContent = "";
    this.title = "";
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
let allMode = false;
const payload = {
  window_days: 21,
  sent_back: 2,
  landed_after_retry: 1,
  by_validator: [{ validator: "tests", count: 2 }],
  by_project: [
    { name: "alpha", sent_back: 2, landed_after_retry: 1, needs_action: 0 },
    { name: "beta", sent_back: 0, landed_after_retry: 0, needs_action: 0 },
  ],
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
  snodoProject: {
    isAll: () => allMode,
    query: (values) => `${allMode ? "" : `project=${chosenProject}&`}days=${values.days}`,
  },
};
const source = process.argv[1];
eval(source);
const all = (node) => [node, ...node.children.flatMap(all)];
function snapshot(container) {
  const nodes = all(container);
  const table = nodes.find((node) => node.className === "gates-records");
  const tableNodes = all(table);
  const panel = nodes.find((node) => node.className === "gates-panel" && node.children[0] && node.children[0].textContent === "Per project");
  return {
    hasPerProject: Boolean(panel),
    perProjectRows: panel ? all(panel).filter((node) => node.className === "gates-bar-row").map((row) => [row.children[0].textContent, row.children[2].textContent]) : [],
    headers: tableNodes.filter((node) => node.tagName === "th").map((node) => node.textContent),
    cells: tableNodes.filter((node) => node.tagName === "tr").slice(1).flatMap((row) => row.children.map((cell) => cell.textContent)),
  };
}
const container = new Node("main");
(async () => {
  await window.snodoViews.gates(container);
  const alpha = snapshot(container);
  const buttons = all(container).filter((node) => node.tagName === "button");
  buttons.find((button) => button.textContent === "7d").click();
  await new Promise((resolve) => setImmediate(resolve));
  allMode = true;
  await window.snodoViews.gates(container);
  const every = snapshot(container);
  allMode = false;
  chosenProject = "beta";
  await window.snodoViews.gates(container);
  const beta = snapshot(container);
  delete window.snodoProject;
  eval(source);
  const fallbackContainer = new Node("main");
  await window.snodoViews.gates(fallbackContainer);
  const fallbackError = all(fallbackContainer).some((node) => node.textContent === "The gates dashboard could not be reached.");
  console.log(JSON.stringify({ requested, alpha, every, beta, fallbackError }));
})();
"""
    result = subprocess.run(
        [node, "-e", harness, source], check=True, capture_output=True, text=True
    )
    rendered = json.loads(result.stdout)
    assert rendered["requested"] == [
        "/api/gates?project=alpha&days=21",
        "/api/gates?project=alpha&days=7",
        "/api/gates?days=7",
        "/api/gates?project=beta&days=7",
        "/api/gates?days=21",
    ]
    assert rendered["alpha"]["hasPerProject"] is False
    assert rendered["alpha"]["perProjectRows"] == []
    assert rendered["alpha"]["headers"] == ["Task", "What stopped it", "Outcome", "When"]
    assert rendered["alpha"]["cells"] == ["task one", "tests", "Landed after a retry", "0h"]
    assert rendered["every"]["hasPerProject"] is True
    assert rendered["every"]["perProjectRows"] == [["alpha", "2"], ["beta", "0"]]
    assert rendered["every"]["headers"] == ["Task", "Project", "What stopped it", "Outcome", "When"]
    assert rendered["every"]["cells"] == ["task one", "alpha", "tests", "Landed after a retry", "0h"]
    assert rendered["beta"]["hasPerProject"] is False
    assert rendered["beta"]["headers"] == ["Task", "What stopped it", "Outcome", "When"]
    assert rendered["beta"]["cells"] == ["task one", "tests", "Landed after a retry", "0h"]
    assert rendered["fallbackError"] is False
