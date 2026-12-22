from pathlib import Path


SOURCE = (Path(__file__).parents[2] / "snodo/web/static/now.js").read_text(encoding="utf-8")


def test_graph_button_is_created_for_each_plan_as_a_sibling_of_expand_button() -> None:
    loop = SOURCE.split("for (const plan of plans) {", 1)[1].split('const waveList =', 1)[0]
    assert 'element("button", "View graph", "now-plan-graph")' in loop
    assert 'graph.type = "button"' in loop
    assert '`View graph for ${plan.name}`' in loop
    assert 'planRow.row.append(graph, graphNote)' in loop
    assert 'planRow.button.append(graph' not in loop


def test_click_loads_and_opens_matching_graph_without_toggling() -> None:
    handler = SOURCE.split('graph.addEventListener("click"', 1)[1].split('planRow.row.append', 1)[0]
    assert 'event.stopPropagation()' in handler
    assert 'await loadGraphScripts()' in handler
    assert 'liveModal.open({ project: project.name, plan: plan.name })' in handler
    assert 'graphNote.textContent = "The graph could not be opened"' in handler
    assert 'graphNote.textContent = ""' in handler


def test_loader_shares_in_flight_work_and_uses_static_assets() -> None:
    loader = SOURCE.split('function loadGraphScripts()', 1)[1].split('function taskRow', 1)[0]
    assert 'if (!graphScriptsReady)' in loader
    assert 'loadScript("plan"' in loader
    assert 'loadScript("plan-live-modal"' in loader
    assert '/static/plan.css' in loader
    assert 'graphScriptsReady = null' in loader
    assert 'fetch(' not in loader
