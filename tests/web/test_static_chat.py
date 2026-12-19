"""Static contract for the dashboard's chat view files and their build."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest


ROOT = Path(__file__).parents[2]
STATIC = ROOT / "snodo" / "web" / "static"
BUILT_SCRIPT = STATIC / "chat.js"
BUILT_STYLESHEET = STATIC / "chat.css"
SOURCE_STYLESHEET = ROOT / "packages" / "snodo-orchestrator-ui" / "src" / "chat.css"
VITE_CONFIG = ROOT / "packages" / "snodo-orchestrator-ui" / "vite.config.ts"
PYPROJECT = ROOT / "pyproject.toml"

COLOUR_LITERAL = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba|hsl|hsla)\(", re.I)
ABSOLUTE_URL = re.compile(r"https?://[^\s'\"`<>)]+", re.I)
# Namespace and documentation URLs emitted by React, React DOM and their
# Markdown/UI libraries; anything else would make a network request.
ALLOWED_BASE_URLS = (
    "http://www.w3.org/",
    "https://react.dev/errors/",
    "https://reactjs.org/docs/error-decoder.html",
    # Links inside deprecation messages of the Markdown libraries; they are
    # text in a console warning and are never fetched.
    "https://github.com/remarkjs/",
    "https://github.com/syntax-tree/",
)


def _selector_classes(css: str) -> list[tuple[str, str]]:
    """Return every (class name, selector prelude) pair in a stylesheet."""
    stripped = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    classes: list[tuple[str, str]] = []
    for prelude in re.findall(r"([^{}]+)\{", stripped):
        selector = prelude.strip()
        if not selector or selector.startswith("@"):
            continue
        for name in re.findall(r"\.([A-Za-z_-][\w-]*)", selector):
            classes.append((name, selector))
    return classes


def _assert_stylesheet_contract(css: str) -> None:
    assert not COLOUR_LITERAL.search(css), "stylesheet contains a colour literal"
    assert "@import" not in css, "stylesheet contains an @import"
    assert not re.search(r"url\(", css, re.I), "stylesheet contains a url(...)"
    for name, selector in _selector_classes(css):
        assert name.startswith("chat-"), f"selector {selector!r} uses class .{name}"


def _is_allowed_url(url: str) -> bool:
    cleaned = url.rstrip(".,;}")
    return cleaned.startswith(ALLOWED_BASE_URLS)


def test_source_chat_stylesheet_satisfies_static_contract() -> None:
    _assert_stylesheet_contract(SOURCE_STYLESHEET.read_text(encoding="utf-8"))


@pytest.mark.skipif(
    not BUILT_STYLESHEET.exists(),
    reason="Built chat stylesheet snodo/web/static/chat.css is absent (run `make chat-ui`).",
)
def test_built_chat_stylesheet_satisfies_static_contract() -> None:
    _assert_stylesheet_contract(BUILT_STYLESHEET.read_text(encoding="utf-8"))


@pytest.mark.skipif(
    not BUILT_SCRIPT.exists(),
    reason="Built chat script snodo/web/static/chat.js is absent (run `make chat-ui`).",
)
def test_built_chat_script_has_no_external_urls() -> None:
    script = BUILT_SCRIPT.read_text(encoding="utf-8")
    disallowed = [url for url in ABSOLUTE_URL.findall(script) if not _is_allowed_url(url)]
    assert disallowed == [], f"built chat script contains external URLs: {disallowed}"


@pytest.mark.skipif(
    not BUILT_SCRIPT.exists() and not BUILT_STYLESHEET.exists(),
    reason="Built chat assets are absent from snodo/web/static (run `make chat-ui`).",
)
def test_built_chat_assets_are_flat_in_static_folder() -> None:
    nested = [
        path
        for path in STATIC.rglob("*")
        if path.parent != STATIC and "chat" in path.name
    ]
    assert nested == [], f"built chat assets must be flat, found nested paths: {nested}"


def test_vite_config_builds_chat_assets_into_dashboard_static() -> None:
    config = VITE_CONFIG.read_text(encoding="utf-8")

    assert re.search(r'entryFileNames:\s*["\']chat\.js["\']', config)
    assert re.search(r'["\']chat\.css["\']', config)
    assert re.search(
        r'outDir:\s*path\.resolve\(\s*here\s*,\s*["\']\.\./\.\./snodo/web/static["\']\s*\)',
        config,
    )


def test_package_data_covers_flat_chat_assets() -> None:
    with PYPROJECT.open("rb") as project_file:
        project = tomllib.load(project_file)

    package_data = project["tool"]["setuptools"]["package-data"]["snodo"]
    assert "web/static/*" in package_data
