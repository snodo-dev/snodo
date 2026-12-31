from pathlib import Path
import re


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
