from pathlib import Path
import json
import shutil
import subprocess

ROOT = Path(__file__).parents[2]
SOURCE = ROOT / "snodo" / "web" / "static" / "protocol-execution.js"

HARNESS_PREFIX = r"""
class Element {
  constructor(tag) {
    this.tagName=tag; this.children=[]; this.className=""; this.textContent="";
    this.parent=null; this.attrs={}; this.handlers={}; this.dataset={};
    this.type=""; this.value=""; this.min=""; this.max=""; this.checked=false;
    this.placeholder=""; this.step="";
  }
  append(...nodes) { for (const node of nodes) { this.children.push(node); node.parent=this; } }
  replaceWith(node) { const index=this.parent.children.indexOf(this); this.parent.children[index]=node; node.parent=this.parent; }
  setAttribute(name, value) { this.attrs[name]=String(value); }
  getAttribute(name) { return this.attrs[name] ?? null; }
  addEventListener(name, fn) { (this.handlers[name] ||= []).push(fn); }
  dispatch(name) { for (const fn of this.handlers[name] || []) fn({target:this}); }
  querySelector(selector) { return flatten(this).find(node => node.className.split(" ").includes(selector.slice(1))) || null; }
}
function flatten(node) { return [node, ...node.children.flatMap(flatten)]; }
global.document={createElement:tag=>new Element(tag)};
"""


def run_harness(script: str) -> dict:
    node = shutil.which("node")
    assert node is not None, "Node.js is required to exercise protocol rendering"
    harness = HARNESS_PREFIX + script
    result = subprocess.run([node, "-e", harness, SOURCE.read_text()], check=True, capture_output=True, text=True)
    return json.loads(result.stdout)


def test_execution_and_rules_render_inputs_bounds_values_defaults_and_failures() -> None:
    rendered = run_harness(r"""
global.window={snodoProtocol:{state:null,registerRenderer(fn){(this.renderers ||= []).push(fn);},setScalar(){}}};
eval(process.argv[1]);
const api=window.snodoProtocol, root=new Element("main");
const state={container:root,data:{execution:{max_retries:4,branch_ttl_days:8,max_recovery_depth:2,max_total_fix_attempts:12,branch_prefix:"work",base_branch:"main",delivery:"local_merge",auto_merge:false,parallel_runs:5,non_blocking:true},rules:[
 {id:"valid",description:"A passing rule",ok:true},
 {id:"invalid",description:"A failing rule",ok:false,detail:"Needs attention"},
 {id:"no-detail",description:"No detail",ok:false}
]}};
api.state=state; api.renderers[0](state);
const section=cls=>root.querySelector("."+cls);
const kv=section("execution-section").querySelector(".kv");
const cells=kv.children.map(cell=>{
  const control=cell.children[1];
  return {
    label: cell.children[0].textContent,
    tag: control.tagName,
    type: control.type || null,
    min: control.min || null,
    max: control.max || null,
    value: control.tagName === "input" ? (control.type === "checkbox" ? String(control.checked) : control.value) : control.textContent,
    placeholder: control.placeholder || null,
    classes: control.className ? control.className.split(" ") : [],
    hint: cell.children[2]?.textContent || null,
  };
});
const rules=section("rules-section").querySelector(".rules").children.map(row=>({pill:row.children[0].className,word:row.children[0].textContent,id:row.children[1].textContent,description:row.children[2].textContent,detail:row.children[3]?.textContent || null}));
const classes=[...new Set(flatten(root).flatMap(n=>n.className.split(" ")).filter(Boolean))];
const failing=api.hasFailingRule(); state.data.rules=[{ok:true}]; const passing=api.hasFailingRule();
state.data={}; api.renderers[0](state);
const defaultCells=section("execution-section").querySelector(".kv").children.map(cell=>{
  const control=cell.children[1];
  return {
    label: cell.children[0].textContent,
    tag: control.tagName,
    value: control.tagName === "input" ? (control.type === "checkbox" ? String(control.checked) : control.value) : control.textContent,
    placeholder: control.placeholder || null,
  };
});
console.log(JSON.stringify({cells,defaultCells,rules,classes,failing,passing}));
""")
    inputs = rendered["cells"][:8]
    assert [(cell["label"], cell["type"]) for cell in inputs] == [
        ("max_retries", "number"), ("branch_ttl_days", "number"), ("max_recovery_depth", "number"),
        ("max_total_fix_attempts", "number"), ("branch_prefix", "text"), ("base_branch", "text"),
        ("queue.parallel_runs", "number"), ("queue.non_blocking", "checkbox"),
    ]
    assert [(cell["min"], cell["max"]) for cell in inputs] == [
        ("0", "10"), ("1", "30"), ("0", "20"), ("1", "100"), (None, None), (None, None), ("1", None), (None, None),
    ]
    assert [cell["value"] for cell in inputs] == ["4", "8", "2", "12", "work", "main", "5", "true"]
    assert inputs[5]["placeholder"] == "unset"
    assert all(cell["tag"] == "input" for cell in inputs)
    assert all(cell["classes"] == [] for cell in inputs)
    read_only = rendered["cells"][8:]
    assert [cell["label"] for cell in read_only] == ["delivery", "auto_merge"]
    assert [cell["value"] for cell in read_only] == ["local_merge", "false"]
    assert all(cell["tag"] != "input" for cell in read_only)
    assert all("protocol file" in cell["hint"] and "not edited here" in cell["hint"] for cell in read_only)
    assert rendered["rules"] == [
        {"pill": "pill pass", "word": "ok", "id": "valid", "description": "A passing rule", "detail": None},
        {"pill": "pill abs", "word": "fail", "id": "invalid", "description": "A failing rule", "detail": "Needs attention"},
        {"pill": "pill abs", "word": "fail", "id": "no-detail", "description": "No detail", "detail": None},
    ]
    assert {"sec", "sec-h", "eyebrow", "sub", "card", "kv", "rules", "pill", "pass", "abs", "dim"} <= set(rendered["classes"])
    assert rendered["failing"] is True and rendered["passing"] is False
    defaults = rendered["defaultCells"]
    assert [cell["value"] for cell in defaults[:8]] == ["3", "7", "3", "10", "task", "", "1", "false"]
    assert defaults[5]["placeholder"] == "unset"
    assert [cell["label"] for cell in defaults[8:]] == ["delivery", "auto_merge"]


def test_change_event_commits_once_with_typed_value_not_on_each_keystroke() -> None:
    rendered = run_harness(r"""
global.window={snodoProtocol:{state:null,registerRenderer(fn){(this.renderers ||= []).push(fn);},setScalar(key,value){ (this.calls ||= []).push([key,value]); }}};
eval(process.argv[1]);
const api=window.snodoProtocol, root=new Element("main");
const state={container:root,data:{execution:{max_retries:4,branch_ttl_days:8,max_recovery_depth:2,max_total_fix_attempts:12,branch_prefix:"work",base_branch:"main",delivery:"local_merge",auto_merge:false,parallel_runs:5,non_blocking:false},rules:[]}};
api.state=state; api.renderers[0](state);
const controls=()=>Object.fromEntries(root.querySelector(".execution-section").querySelector(".kv").children
  .filter(cell=>cell.children[1].tagName==="input")
  .map(cell=>[cell.children[0].textContent,cell.children[1]]));
let byLabel=controls();
byLabel.max_retries.value="6";
byLabel.max_retries.dispatch("input");
const afterTyping=(api.calls || []).length;
byLabel.max_retries.dispatch("change");
const afterNumber=(api.calls || []).length;
byLabel.branch_prefix.value="feature";
byLabel.branch_prefix.dispatch("change");
byLabel.base_branch.value="";
byLabel.base_branch.dispatch("change");
byLabel["queue.non_blocking"].checked=true;
byLabel["queue.non_blocking"].dispatch("change");
let afterRender=null;
api.renderers[0](state);
const calls=api.calls;
console.log(JSON.stringify({afterTyping,afterNumber,calls}));
""")
    assert rendered["afterTyping"] == 0
    assert rendered["afterNumber"] == 1
    assert rendered["calls"] == [
        ["execution.max_retries", "6"],
        ["execution.branch_prefix", "feature"],
        ["execution.base_branch", ""],
        ["queue.non_blocking", True],
    ]
    assert 'addEventListener("input"' not in SOURCE.read_text()


def test_override_is_shown_and_marked_after_render() -> None:
    rendered = run_harness(r"""
global.window={snodoProtocol:{state:null,registerRenderer(fn){(this.renderers ||= []).push(fn);},setScalar(){}}};
eval(process.argv[1]);
const api=window.snodoProtocol, root=new Element("main");
const state={container:root,scalars:{},data:{execution:{max_retries:4,branch_ttl_days:8,max_recovery_depth:2,max_total_fix_attempts:12,branch_prefix:"work",base_branch:"main",delivery:"local_merge",auto_merge:false,parallel_runs:5,non_blocking:false},rules:[]}};
state.scalars={"execution.max_retries":"6","execution.branch_ttl_days":"8","execution.branch_prefix":"feature","execution.base_branch":"release","queue.non_blocking":true};
api.state=state; api.renderers[0](state);
const inputs=root.querySelector(".execution-section").querySelector(".kv").children
  .filter(cell=>cell.children[1].tagName==="input")
  .map(cell=>({label:cell.children[0].textContent,value:cell.children[1].type==="checkbox"?cell.children[1].checked:cell.children[1].value,mod:cell.children[1].className.split(" ").includes("mod")}));
console.log(JSON.stringify({inputs}));
""")
    by_label = {item["label"]: item for item in rendered["inputs"]}
    assert by_label["max_retries"] == {"label": "max_retries", "value": "6", "mod": True}
    assert by_label["branch_ttl_days"] == {"label": "branch_ttl_days", "value": "8", "mod": False}
    assert by_label["branch_prefix"] == {"label": "branch_prefix", "value": "feature", "mod": True}
    assert by_label["base_branch"] == {"label": "base_branch", "value": "release", "mod": True}
    assert by_label["queue.non_blocking"] == {"label": "queue.non_blocking", "value": True, "mod": True}
    assert by_label["max_recovery_depth"]["mod"] is False
    assert by_label["queue.parallel_runs"]["mod"] is False


def test_delivery_and_auto_merge_are_read_only_without_inputs() -> None:
    source = SOURCE.read_text()
    assert "readOnlyCell(\"delivery\"" in source
    assert "readOnlyCell(\"auto_merge\"" in source
    assert "Set in the protocol file and not edited here." in source
    for forbidden in ('"execution.delivery"', '"execution.auto_merge"', "execution.integrations", "prepare_command", "disagreement_policy"):
        assert forbidden not in source


def test_execution_renderer_uses_safe_dom() -> None:
    source = SOURCE.read_text()
    assert "innerHTML" not in source
    assert "insertAdjacentHTML" not in source
