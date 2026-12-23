from pathlib import Path


ROOT = Path(__file__).parents[2]
SOURCE = (ROOT / "snodo/web/static/now.js").read_text(encoding="utf-8")
STYLE = (ROOT / "snodo/web/static/now.css").read_text(encoding="utf-8")


def test_open_plan_link_is_a_sibling_with_encoded_route_and_accessible_label() -> None:
    loop = SOURCE.split("for (const plan of plans) {", 1)[1].split("const waveList =", 1)[0]
    assert 'element("a", "Open plan", "now-plan-open")' in loop
    assert '#/plan?project=${encodeURIComponent(project.name)}' in loop
    assert '&plan=${encodeURIComponent(plan.name)}&autoplay=1' in loop
    assert 'openPlan.setAttribute("aria-label", `Open plan ${plan.name}`)' in loop
    assert 'openPlan.addEventListener("click", (event) => event.stopPropagation())' in loop
    assert 'planRow.row.append(openPlan)' in loop
    assert 'planRow.button.append(openPlan)' not in loop


def test_open_plan_link_matches_graph_button_styles() -> None:
    assert '.now-plan-graph, .now-plan-open {' in STYLE
    assert '.now-plan-graph:hover, .now-plan-open:hover {' in STYLE
    assert '.now-plan-graph:focus-visible, .now-plan-open:focus-visible {' in STYLE
