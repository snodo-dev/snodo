from pathlib import Path


SHELL = Path(__file__).parents[2] / "snodo" / "web" / "static" / "index.html"


def test_plan_is_a_routable_view_without_its_own_navigation_button() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert 'names.push("plan")' in html
    assert '<section class="view" id="view-plan" aria-label="Plan" data-nav-group="plans" hidden></section>' in html
    assert 'data-view="plan"' not in html
    assert 'viewContainer(name).dataset.navGroup || name' in html
    assert 'button.dataset.view === navGroup' in html


def test_hash_query_is_preserved_and_navigation_refreshes() -> None:
    html = SHELL.read_text(encoding="utf-8")
    navigate = html.split("function navigate()", maxsplit=1)[1].split(
        'document.querySelectorAll("nav [data-view]").forEach((button) => {\n        button.addEventListener',
        maxsplit=1,
    )[0]

    assert '.split("?")[0]' in navigate
    assert 'window.addEventListener("hashchange", navigate)' in html
    assert 'refresh(name)' in navigate
    for forbidden in ("http://", "https://", "innerHTML"):
        assert forbidden not in html
