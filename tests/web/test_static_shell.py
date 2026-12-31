from pathlib import Path


SHELL = Path(__file__).parents[2] / "snodo" / "web" / "static" / "index.html"


def test_static_shell_has_views_and_hash_navigation() -> None:
    html = SHELL.read_text(encoding="utf-8")

    for name in ("now", "delivery", "stats", "gates", "plans", "mail"):
        assert f'id="view-{name}"' in html
        assert f'data-view="{name}"' in html
        assert f'data-hash="#/{name}"' in html
    assert '<button type="button" data-view="mail" data-hash="#/mail">Mail</button>' in html
    assert '<section class="view" id="view-mail" aria-label="Mail" hidden></section>' in html
    assert '"plans", "mail", "protocol"' in html
    assert 'location.hash = "/now"' in html
    assert 'script.src = `/static/${name}.js`' in html


def test_static_shell_preloads_markdown_before_rendering_views() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert 'script.src = "/static/markdown.js"' in html
    assert "const markdownReady = new Promise" in html
    assert html.index('script.src = "/static/markdown.js"') < html.index("await markdownReady")
    assert html.index("await markdownReady") < html.index("await render(guardContainer(container, valid))")
    assert "script.onload = resolve" in html
    assert "script.onerror = resolve" in html


def test_static_shell_has_themes_and_view_contract() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert "prefers-color-scheme: light" in html
    assert 'data-theme="dark"' in html
    assert 'data-theme="light"' in html
    assert "color-scheme: dark" in html
    assert "window.snodoViews" in html
    assert "setInterval(() => refresh(active), 10000)" in html
    assert "innerHTML" not in html


def test_static_shell_does_not_reference_external_hosts() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert "http://" not in html
    assert "https://" not in html


def test_shell_uses_cloud_tokens_and_legacy_aliases() -> None:
    html = SHELL.read_text(encoding="utf-8")
    tokens = html.split("    * { box-sizing:border-box; }", maxsplit=1)[0]

    for token, value in (
        ("--bg", "#060a0b"), ("--bg-2", "#0b1215"),
        ("--teal", "#2dd4bf"), ("--pass", "#4ade80"),
        ("--blocked", "#ff6b5e"), ("--abstained", "#e0a83a"),
        ("--running", "#38bdf8"), ("--line", "rgba(255,255,255,.06)"),
    ):
        assert f"{token}:{value}" in tokens
    for token in ("--background", "--surface", "--border", "--text", "--muted", "--accent", "--amber", "--red", "--green", "--mono"):
        assert token in tokens
    assert "--background:var(--bg)" in tokens
    assert "--surface:var(--bg-2)" in tokens


def test_shell_topbar_matches_cloud_and_uses_location_host() -> None:
    html = SHELL.read_text(encoding="utf-8")
    assert "height:56px" in html
    assert "max-width:1480px" in html
    assert "backdrop-filter:blur(16px)" in html
    assert 'class="brand-name">snod<span>o</span>' in html
    assert 'class="local">local</span>' in html
    assert 'getElementById("host").textContent = location.host' in html
    assert 'id="project-identity"' in html
    assert 'fetch("/api/identity")' in html
    assert 'label.title = `${identity.name}: ${identity.remote}`' in html
    assert "label.append(name, separator, remote)" in html
    assert "127.0.0.1:7878" not in html
    assert "fonts.googleapis.com" not in html
    assert "Archivo" in html and "Hanken Grotesk" in html and "JetBrains Mono" in html


def test_shell_has_no_hex_colours_outside_token_block() -> None:
    import re

    html = SHELL.read_text(encoding="utf-8")
    css = html.split("<style>", maxsplit=1)[1].split("</style>", maxsplit=1)[0]
    token_end = css.index("    * { box-sizing:border-box; }")
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css[token_end:])


def test_static_shell_has_first_render_loading_skeleton() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert "const rendered = new Set()" in html
    assert "const firstRender = !rendered.has(name)" in html
    assert "const skeleton = firstRender ? showSkeleton(container) : null" in html
    assert "rendered.add(name)" in html
    assert 'container.setAttribute("aria-busy", "true")' in html
    assert 'status.textContent = "Loading"' in html
    assert 'status.setAttribute("role", "status")' in html
    assert 'container.removeAttribute("aria-busy")' in html
    assert 'container.replaceChildren(skeleton)' in html
    assert "innerHTML" not in html


def test_static_shell_skeleton_has_reduced_motion_and_token_styles() -> None:
    import re

    html = SHELL.read_text(encoding="utf-8")
    css = html.split("<style>", maxsplit=1)[1].split("</style>", maxsplit=1)[0]
    token_end = css.index("    * { box-sizing:border-box; }")
    component_css = css[token_end:]

    assert ".view-skeleton" in component_css
    assert ".skeleton-heading" in component_css
    assert ".skeleton-card" in component_css
    assert ".skeleton-list" in component_css
    assert "@media (prefers-reduced-motion: reduce)" in component_css
    assert "animation:none" in component_css
    assert "color-mix(" in component_css
    hex_colour = r"#[0-9a-fA-F]{3,8}\b"
    assert re.search(hex_colour, "#12aB34")  # A six-digit hex colour must be rejected.
    assert not re.search(hex_colour, component_css)
    assert "rgba(" not in component_css


def test_static_shell_failure_replaces_skeleton_with_existing_message() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert 'showMessage(container, "This view could not be loaded.")' in html
    assert 'showMessage(container, "This view is unavailable.")' in html
    assert "container.replaceChildren(line)" in html
    assert 'container.removeAttribute("aria-busy")' in html


def test_static_shell_removes_skeleton_when_view_appends_fetch_error() -> None:
    html = SHELL.read_text(encoding="utf-8")
    render_success = html.split("await render(guardContainer(container, valid))", maxsplit=1)[1].split(
        "markUpdated()", maxsplit=1
    )[0]

    assert "if (skeleton && skeleton.parentNode === container) skeleton.remove()" in render_success
    assert "container.removeAttribute(\"aria-busy\")" in render_success


def test_static_shell_has_chat_tab_and_view() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert 'data-view="chat"' in html
    assert 'data-hash="#/chat"' in html
    assert 'title="Dispatch (experimental)"' in html
    assert '>Dispatch</button>' in html
    assert 'id="view-chat" aria-label="Dispatch"' in html
    assert 'names.push("chat")' in html


def test_static_shell_no_longer_mentions_orchestrator_view() -> None:
    html = SHELL.read_text(encoding="utf-8")

    for retired in (
        "data-view=\"orchestrator\"",
        "id=\"view-orchestrator\"",
        "names.push(\"orchestrator\")",
        'href="/static/orchestrator.css"',
        'src="/static/orchestrator.js"',
        '"orchestrator"',
        "Orchestrator",
    ):
        assert retired not in html


def test_static_shell_explains_missing_chat_build() -> None:
    html = SHELL.read_text(encoding="utf-8")

    assert "The Dispatch page has not been built" in html
    assert "packages/snodo-orchestrator-ui/README.md" in html
    assert 'name === "chat" ? chatNotBuiltMessage' in html
    assert 'stylesheet.addEventListener("error", fail)' in html
    assert "http://" not in html
    assert "https://" not in html
