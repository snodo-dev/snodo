"""Static layout checks for the getting-started page stylesheet."""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).parents[2]
STYLESHEET = ROOT / "snodo" / "web" / "static" / "start.css"


def _rules(css: str) -> list[tuple[str, dict[str, str]]]:
    text = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    rules: list[tuple[str, dict[str, str]]] = []
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
        declarations: dict[str, str] = {}
        for part in match.group(2).split(";"):
            if ":" not in part:
                continue
            name, value = part.split(":", 1)
            declarations[name.strip()] = value.strip()
        for selector in match.group(1).split(","):
            cleaned = " ".join(selector.split())
            if cleaned:
                rules.append((cleaned, declarations))
    return rules


def _declarations(rules: list[tuple[str, dict[str, str]]], selector: str) -> dict[str, str]:
    for rule_selector, declarations in rules:
        if rule_selector == selector:
            return declarations
    raise AssertionError(f"missing rule for {selector}")


def test_side_column_overrides_dashboard_nav_and_stays_above_content() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    rules = _rules(css)

    side = _declarations(rules, ".start-page nav.start-steps-side")
    assert side.get("display") == "block"
    assert side.get("order") == "0"
    assert side.get("overflow") == "visible"

    # On a phone the side column still takes the full width before the content.
    phone = css.split("@media (max-width: 720px)", 1)[1]
    assert ".start-page .start-steps-side" in phone
    assert "flex: 1 1 100%" in phone
    assert "max-width: none" in phone


def test_dashboard_bar_is_hidden_only_while_getting_started_is_shown() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    rules = _rules(css)

    bar = _declarations(rules, "body:has(#view-start:not([hidden])) .topbar")
    assert bar.get("display") == "none"
    page = _declarations(rules, "body:has(#view-start:not([hidden])) > main")
    assert page.get("padding-top") == "0"

    for selector, declarations in rules:
        if declarations.get("display") == "none" and selector.endswith(".topbar"):
            assert "#view-start:not([hidden])" in selector


def test_blocks_have_the_same_space_between_them() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    rules = _rules(css)

    for selector in (
        ".start-page .start-choice-grid + .start-field",
        ".start-page .start-rows + .start-field",
        ".start-page .start-rows + .start-pick",
        ".start-page .start-pick + .start-pick",
        ".start-page .start-notice-attention .start-command + .start-button",
    ):
        declarations = _declarations(rules, selector)
        margin = declarations.get("margin-top", "")
        match = re.fullmatch(r"(\d+)px", margin)
        assert match, f"{selector}: {margin!r}"
        assert 22 <= int(match.group(1)) <= 26, f"{selector}: {margin}"


def test_house_rules_prose_and_command_use_the_right_fonts() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    rules = _rules(css)

    prose = _declarations(rules, ".start-page .start-row-text")
    assert "font" not in prose
    assert "font-family" not in prose
    command = _declarations(rules, ".start-page .start-rule-command")
    assert command.get("display") == "block"
    assert "var(--mono)" in command.get("font", "")
