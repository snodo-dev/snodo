from pathlib import Path
import json
import shutil
import subprocess


SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "stats.js"


def test_stats_view_registers_requests_endpoint_and_formats_missing_values() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert "window.snodoViews.stats" in source
    assert '"/api/stats"' in source
    assert "queryFor({ days: selectedDays })" in source
    assert "window.snodoProject" in source
    assert '"n/a"' in source
    assert "textContent" in source
    assert "innerHTML" not in source
    assert "[7, 30, 90]" in source
    assert "first_token" not in source
    assert "First token" not in source
    assert "not recorded" not in source


def test_stats_view_uses_server_cache_rate_and_estimated_cost() -> None:
    source = SCRIPT.read_text(encoding="utf-8").replace("\n", " ")
    assert '["Cache hit rate", totals.cache_hit_pct, 1]' in source
    assert '["Est. cost", totals.cost, 2]' in source
    assert "cache_read_tokens" not in source
    assert 'title: "Est. cost"' in source
    assert "model.cost == null" in source
    assert "estimated_cost_calls" in source
    assert "models.dev rates" in source
    assert "recorded cost of calls that have one" in source


def test_stats_view_hides_columns_without_data() -> None:
    source = SCRIPT.read_text(encoding="utf-8").replace("\n", " ")
    assert "column.always || models.some(column.present)" in source
    assert "Number(model.landed) > 0" in source
    assert "present: () => hasLanded" in source
    for field in ("cache_hit_pct", "output_tokens_per_second", "median_call_seconds", "cost"):
        assert f"present: (model) => model.{field} != null" in source
    for title in ("Model", "Calls", "Input", "Output"):
        assert f'{{ title: "{title}", value: (model) =>' in source
    assert source.count("always: true") == 4


def test_stats_view_contains_daily_chart_table_and_expected_columns() -> None:
    source = SCRIPT.read_text(encoding="utf-8").replace("\n", " ")
    for feature in ("Daily tokens", "stats-chart", "By model", "Cache hit", "Tok/s", "Avg call", "Est. cost", "Landed", "First try"):
        assert feature in source


def test_stats_asks_for_chosen_project_and_days_and_keeps_days_across_projects() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise Stats rendering"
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
  window_days: 7,
  totals: { totals: { calls: 0 }, models: [], notes: [] },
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
  await window.snodoViews.stats(container);
  const buttons = all(container).filter((node) => node.tagName === "button");
  buttons.find((button) => button.textContent === "30d").click();
  await new Promise((resolve) => setImmediate(resolve));
  chosenProject = "beta";
  await window.snodoViews.stats(container);
  delete window.snodoProject;
  eval(source);
  const fallbackContainer = new Node("main");
  await window.snodoViews.stats(fallbackContainer);
  const fallbackError = all(fallbackContainer).some((node) => node.textContent === "The stats dashboard could not be reached.");
  console.log(JSON.stringify({ requested, fallbackError }));
})();
"""
    result = subprocess.run(
        [node, "-e", harness, source], check=True, capture_output=True, text=True
    )
    rendered = json.loads(result.stdout)
    assert rendered["requested"] == [
        "/api/stats?project=alpha&days=7",
        "/api/stats?project=alpha&days=30",
        "/api/stats?project=beta&days=30",
        "/api/stats?days=7",
    ]
    assert rendered["fallbackError"] is False
