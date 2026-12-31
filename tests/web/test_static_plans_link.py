from pathlib import Path


SCRIPT = Path(__file__).parents[2] / "snodo" / "web" / "static" / "plans.js"


def test_plan_names_link_to_encoded_graph_url() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    assert 'element(plan.name ? "a" : "span", plan.name || "", "plans-name")' in source
    assert 'if (plan.name) {' in source
    assert (
        '#/plan?project=${encodeURIComponent(plan.project || "")}'
        '&plan=${encodeURIComponent(plan.name)}' in source
    )
    assert 'name.href = `#/plan?' in source
    assert '/api/plans${projectQuery()}' in source
    assert 'if (plan.intent) name.title = plan.intent;' in source
    assert 'textContent' in source
    assert 'innerHTML' not in source


def test_plan_delivery_labels_are_unchanged() -> None:
    source = SCRIPT.read_text(encoding="utf-8")

    for label in ('running', 'in main', 'not in main', 'no branch on record'):
        assert f'delivery = "{label}";' in source
