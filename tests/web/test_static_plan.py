from pathlib import Path
import re
import shutil
import subprocess


STATIC = Path(__file__).parents[2] / "snodo" / "web" / "static"


def test_plan_view_is_read_only_and_renders_text() -> None:
    script = (STATIC / "plan.js").read_text(encoding="utf-8")

    assert "window.snodoViews.plan = function" in script
    assert "fetch(`/api/plan?${query}`)" in script
    assert "fetch(`/api/plan/links?${query}`)" in script
    assert len(re.findall(r"\bfetch\s*\(", script)) == 3
    assert not re.search(r"\bmethod\s*:", script)
    assert "innerHTML" not in script
    assert "outerHTML" not in script
    assert "insertAdjacentHTML" not in script
    assert "textContent = text" in script
    assert "document.createElement(tag)" in script


def test_plan_stylesheet_exists() -> None:
    assert (STATIC / "plan.css").is_file()


def test_plan_view_wires_legend_lifecycle() -> None:
    script = (STATIC / "plan.js").read_text(encoding="utf-8")

    assert '"plan-render", "plan-legend", "plan-controls", "plan-now"' in script
    assert "root.append(heading, sceneHost, nowHost, legendHost, controlsHost)" in script
    assert "state.legend = window.snodoPlan.legend.create(legendHost)" in script
    assert "current.legend.destroy()" in script


def test_plan_view_wires_stage_modal() -> None:
    script = (STATIC / "plan.js").read_text(encoding="utf-8")

    assert '"plan-modal", "plan-duration", "plan-strip", "plan-render"' in script
    assert script.count("onSelectStage:") == 2
    assert "window.snodoPlan.modal.create()" in script
    assert "const stageQuery = new URLSearchParams({ project, plan: name, kind: stage.kind, ref: stage.ref || \"\" })" in script
    assert "fetch(`/api/plan/stage?${stageQuery}`)" in script
    assert "new URLSearchParams({ project, plan: name, kind: stage.kind" in script
    assert "current.modal.close()" in script
    assert "current.stageRequest++" in script


def test_plan_view_follows_the_shared_project_choice() -> None:
    script = (STATIC / "plan.js").read_text(encoding="utf-8")

    assert "window.snodoProject" in script
    assert "choice.onChange(handleProjectChange)" in script
    assert 'location.hash = "#/plans"' in script
    assert "choice.choose(project)" in script

def test_graph_opened_from_the_list_of_all_projects_chooses_the_plan_project() -> None:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise the plan page"
    script = (STATIC / "plan.js").read_text(encoding="utf-8")
    harness = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
class Element {
  constructor(tag) { this.tag = tag; this.children = []; this.parentNode = null; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = [...children]; }
}
const document = { createElement: (tag) => new Element(tag), head: { append() {} } };
const location = { hash: '#/plan?project=shop&plan=Plan%20A' };
let selected = '';
const projects = ['shop', 'other'];
const listeners = [];
const choice = {
  isAll: () => selected === '' && projects.length > 1,
  chosen: () => selected,
  choose(value) {
    if (!projects.includes(value) || value === selected) return;
    selected = value;
    listeners.slice().forEach((listener) => listener(selected));
  },
  onChange(listener) { listeners.push(listener); },
};
const mounted = [];
const window = { snodoProject: choice, snodoPlan: {} };
vm.runInNewContext(process.argv[1], { window, document, location, URLSearchParams, Promise, Error, Array, JSON, setTimeout });
window.snodoPlan.mount = (container, options) => {
  mounted.push({ container, project: options.project, plan: options.plan });
  return { refresh: async () => {}, destroy() {} };
};
(async () => {
  const container = new Element('main');
  await window.snodoViews.plan(container);
  assert.equal(choice.isAll(), false);
  assert.equal(choice.chosen(), 'shop');
  assert.equal(mounted.length, 1);
  assert.equal(mounted[0].project, 'shop');
  assert.equal(mounted[0].plan, 'Plan A');
})().catch((error) => { console.error(error); process.exitCode = 1; });
"""
    result = subprocess.run([node, "-e", harness, script], check=False, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
