"""Exercise coder prefixes in the standalone plan layout and renderer."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).parents[2] / "snodo/web/static"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


def build(detail):
    harness = """
    global.window = {};
    eval(process.argv[1]);
    console.log(JSON.stringify(window.snodoPlan.layout.build(JSON.parse(process.argv[2]))));
    """
    result = subprocess.run(
        [NODE, "-e", harness, (STATIC / "plan-layout.js").read_text(), json.dumps(detail)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def test_coder_prefix_preserves_label_and_validator_has_none():
    name = "openai/" + "long-model-name-" * 3
    detail = {"waves": [{"tasks": ["task"]}], "events": [
        {"type": "dispatch", "task": "task", "coder": name},
        {"type": "validate", "task": "task", "validators": ["review"]},
    ]}
    agents = [n for n in build(detail)["nodes"] if n["kind"] == "agent"]
    assert agents[0]["prefix"] == "coder:"
    assert agents[0]["label"] == name[:29] + "…"
    assert agents[1]["label"] == "review"
    assert "prefix" not in agents[1]


def test_merge_width_includes_coder_prefix():
    name = "openai/gpt-6.1-terra"
    base = {"waves": [{"tasks": ["task"]}]}
    coder = build({**base, "events": [{"type": "dispatch", "task": "task", "coder": name}]})
    validator = build({**base, "events": [{"type": "validate", "task": "task", "validators": [name]}]})
    def merge_x(layout):
        return next(n["x"] for n in layout["nodes"] if n["kind"] == "merge")

    assert merge_x(coder) - merge_x(validator) == pytest.approx(len("coder: ") * 6.2)


def test_rendered_prefix_precedes_model_only_for_coder():
    source = Path(__file__).with_name("test_static_plan_render.py").read_text()
    stub = source.split('    harness = r"""', 1)[1].split('    const detail =', 1)[0]
    harness = stub + r"""
    const detail = {waves: [{tasks: ['task']}], events: [
      {type: 'dispatch', task: 'task', coder: 'openai/gpt-6.1-terra'},
      {type: 'validate', task: 'task', validators: ['review']}
    ]};
    const layout = context.window.snodoPlan.layout.build(detail);
    const host = new Element('div', document);
    const scene = context.window.snodoPlan.render.create(host, layout,
      {duration: 100, tasks: {}, waves: []});
    scene.draw(100);
    const groups = host.querySelectorAll('g').filter(g => g.__data__ && g.__data__.kind === 'agent');
    const coder = groups.find(g => g.__data__.role === 'coder').querySelectorAll('text')[1];
    const validator = groups.find(g => g.__data__.role === 'validator').querySelectorAll('text')[1];
    assert.equal(coder.textContent, 'coder: openai/gpt-6.1-terra');
    assert.ok(coder.attrs.fill.includes('--muted'));
    assert.equal(validator.textContent, 'review');
    scene.destroy();
    """
    subprocess.run([NODE, "-e", harness, str(STATIC)], check=True, text=True)
