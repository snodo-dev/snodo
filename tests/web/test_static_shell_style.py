from pathlib import Path


SHELL = Path(__file__).parents[2] / "snodo" / "web" / "static" / "index.html"


def test_shell_loads_optional_stylesheet_for_each_view() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert 'stylesheet.href = `/static/${name}.css`' in html
    assert 'script.src = `/static/${name}.js`' in html
    assert 'stylesheet.onerror' not in html
    assert 'failed.add(name)' not in html.split('stylesheet.href', maxsplit=1)[1].split(
        'const script', maxsplit=1
    )[0]


def test_shell_has_shared_view_styles() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert ".view h1, .view h2, .view h3, .view h4" in html
    assert ".view table" in html
    assert '.view button[aria-pressed="true"]' in html
    assert ".view :focus-visible" in html
    assert ".view .view-message" in html
    assert "font-variant-numeric:tabular-nums" in html or "font-variant-numeric: tabular-nums" in html


def test_shell_project_selection_is_accessible_and_fits_the_header() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert '<script src="/static/project-choice.js"></script>' in html
    assert ".project-select:focus-visible" in html
    assert "outline:2px solid var(--accent)" in html
    assert ".project-select" in html and "max-width:38vw" in html
    assert ".project-label" in html
    assert ".project-remote" in html


def test_header_menu_rules_for_each_width() -> None:
    html = SHELL.read_text(encoding="utf-8")
    css = html.split("<style>", maxsplit=1)[1].split("</style>", maxsplit=1)[0]

    assert "@media (max-width:1479px)" in css
    assert "@media (max-width:1023px)" in css
    wide = css.split("@media (max-width:1479px)", maxsplit=1)[1].split(
        "@media (max-width:1280px)", maxsplit=1
    )[0]
    assert ".project-remote, .host, .updated { display:none; }" in wide
    narrow = css.split("@media (max-width:1023px)", maxsplit=1)[1]
    assert "order:3" in narrow
    assert "flex:1 0 100%" in narrow
    assert "flex-wrap:wrap" in narrow
    assert "main { padding:16px 16px 48px; }" in narrow
    base = css.split("@media (max-width:1479px)", maxsplit=1)[0]
    assert "nav { display:flex; flex:0 0 auto; gap:2px; overflow:visible; }" in base
    assert ".topbar button:focus-visible { outline:2px solid var(--accent); outline-offset:2px; }" in base


def test_page_starts_below_the_header_however_tall_it_is() -> None:
    html = SHELL.read_text(encoding="utf-8")
    css = html.split("<style>", maxsplit=1)[1].split("</style>", maxsplit=1)[0]

    topbar = css.split("    .topbar {", maxsplit=1)[1].split("}", maxsplit=1)[0]
    main = css.split("    main {", maxsplit=1)[1].split("}", maxsplit=1)[0]
    assert "position:sticky" in topbar
    assert "position:fixed" not in topbar
    assert "padding:24px 32px 48px" in main
    assert "padding:80px" not in css
    assert "padding:96px" not in css


def test_update_notice_is_below_the_header_in_the_page_flow_and_announced_once() -> None:
    html = SHELL.read_text(encoding="utf-8")
    css = html.split("<style>", maxsplit=1)[1].split("</style>", maxsplit=1)[0]

    header_end = html.index("</header>")
    notice_start = html.index('id="update-notice"')
    main_start = html.index("<main>")
    assert header_end < notice_start < main_start
    notice_tag = html[notice_start:html.index(">", notice_start) + 1]
    assert 'role="status"' in notice_tag
    assert 'aria-live="polite"' in notice_tag
    assert "hidden" in notice_tag

    notice_rule = css.split(".update-notice {", maxsplit=1)[1].split("}", maxsplit=1)[0]
    assert "position:fixed" not in notice_rule
    assert "position:absolute" not in notice_rule
    assert "margin:0" in notice_rule
    assert "snodo was updated. Restart the dashboard to use the new version." in html
    assert "setInterval(checkRestart, 60000)" in html
    assert "identity.restart_needed !== false" in html


def test_long_project_name_and_remote_shorten_with_full_titles() -> None:
    html = SHELL.read_text(encoding="utf-8")
    css = html.split("<style>", maxsplit=1)[1].split("</style>", maxsplit=1)[0]

    for rule in (".project-name", ".project-select", ".project-remote"):
        block = css.split(rule, maxsplit=1)[1].split("}", maxsplit=1)[0]
        assert "overflow:hidden" in block
        assert "text-overflow:ellipsis" in block
        assert "white-space:nowrap" in block
    assert "name.title = identity.name;" in html
    assert "remote.title = identity.remote;" in html
    assert "option.title = option.textContent;" in html
    assert "select.title = identity.name;" in html


def test_every_menu_entry_is_inside_the_window_and_page_starts_below_the_header() -> None:
    import json

    import pytest

    sync_api = pytest.importorskip("playwright.sync_api")
    html = SHELL.read_text(encoding="utf-8")
    long_name = "alpha-project-with-a-really-long-name"
    long_remote = "github.com/organisation/a-very-long-repository-name-that-keeps-going"
    projects = [
        {"name": long_name, "path": "/work/alpha", "current": True},
        {"name": "beta", "path": "/work/beta", "current": False},
        {"name": "gamma", "path": "/work/gamma", "current": False},
    ]
    identity = {"name": long_name, "remote": long_remote}

    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except Exception as error:  # pragma: no cover - depends on local browser install
            pytest.skip(f"Playwright browser is not available: {error}")
        try:
            page = browser.new_page()

            def respond(route):
                url = route.request.url
                if "/api/projects" in url:
                    route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps(projects),
                    )
                elif "/api/identity" in url:
                    route.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps(identity),
                    )
                elif url.endswith("index.html") or url.rstrip("/").endswith("dashboard.local"):
                    route.fulfill(status=200, content_type="text/html", body=html)
                elif url.endswith(".js"):
                    route.fulfill(status=200, content_type="application/javascript", body="")
                elif url.endswith(".css"):
                    route.fulfill(status=200, content_type="text/css", body="")
                else:
                    route.fulfill(status=200, body="")

            page.route("**/*", respond)
            for width in (1480, 1280, 1024, 420):
                page.set_viewport_size({"width": width, "height": 800})
                page.goto("http://dashboard.local/")
                page.wait_for_function("!!document.querySelector('.project-select')")
                measured = page.evaluate(
                    """() => {
                      const header = document.querySelector('.topbar').getBoundingClientRect();
                      const notice = document.querySelector('#update-notice');
                      const noticeRect = notice && !notice.hidden ? notice.getBoundingClientRect() : null;
                      const main = document.querySelector('main').getBoundingClientRect();
                      const buttons = [...document.querySelectorAll('nav button')].map((button) => {
                        const rect = button.getBoundingClientRect();
                        const style = getComputedStyle(button);
                        return {
                          text: button.textContent,
                          visible: style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0,
                          inside: rect.left >= 0 && rect.right <= innerWidth && rect.top >= 0 && rect.bottom <= innerHeight,
                        };
                      });
                      const visible = (selector) => {
                        const element = document.querySelector(selector);
                        if (!element) return false;
                        const rect = element.getBoundingClientRect();
                        const style = getComputedStyle(element);
                        return style.display !== 'none' && style.visibility !== 'hidden'
                          && rect.width > 0 && rect.height > 0
                          && rect.left >= 0 && rect.right <= innerWidth
                          && rect.top >= 0 && rect.bottom <= innerHeight;
                      };
                      return {
                        menuInside: buttons.length === 10 && buttons.every((button) => button.visible && button.inside),
                        pageStartsBelowHeader: main.top >= header.bottom - 0.5,
                        pageStartsBelowNotice: !noticeRect || main.top >= noticeRect.bottom - 0.5,
                        noticeVisible: Boolean(noticeRect) && noticeRect.width > 0 && noticeRect.height > 0,
                        selectVisible: visible('.project-select'),
                        themeVisible: visible('.theme-button'),
                        selectTitle: document.querySelector('.project-select').title,
                      };
                    }"""
                )
                assert measured["menuInside"], f"menu entry clipped at {width}px: {measured}"
                assert measured["pageStartsBelowHeader"], f"page starts behind header at {width}px: {measured}"
                assert measured["pageStartsBelowNotice"], f"page starts behind notice at {width}px: {measured}"
                assert measured["noticeVisible"], f"restart notice missing at {width}px: {measured}"
                assert measured["selectVisible"], f"project selection missing at {width}px: {measured}"
                assert measured["themeVisible"], f"theme button missing at {width}px: {measured}"
                assert measured["selectTitle"] == long_name
        finally:
            browser.close()
