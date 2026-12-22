"""Static contracts for live plan indicators and the graph dialog."""

import re
from pathlib import Path

STYLE = Path(__file__).parents[2] / "snodo/web/static/plan.css"


def rule(style, selector):
    match = re.search(rf"{re.escape(selector)}\s*\{{([^}}]*)\}}", style)
    assert match, selector
    return match.group(1)


def test_live_indicators_use_themed_color_and_pulse():
    style = STYLE.read_text()
    dot = rule(style, ".plan-live-dot circle")
    chip = rule(style, ".plan-running")
    leading = rule(style, ".plan-running::before")
    assert "fill: var(--plan-validator)" in dot
    assert "var(--plan-validator)" in chip
    assert "var(--surface)" in chip
    assert "background: var(--plan-validator)" in leading
    for indicator in (dot, leading):
        assert "animation: plan-live-pulse 2s" in indicator
    assert re.search(r"@keyframes\s+plan-live-pulse\s*\{", style)
    assert "opacity:" in style and "transform: scale(" in style


def test_reduced_motion_disables_both_animations():
    style = STYLE.read_text()
    match = re.search(
        r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{([^}]+\})", style
    )
    assert match
    reduced = match.group(1)
    assert ".plan-live-dot circle" in reduced
    assert ".plan-running::before" in reduced
    assert re.search(r"animation\s*:\s*none\s*;", reduced)


def test_live_modal_rules_use_theme_variables():
    style = STYLE.read_text()
    backdrop = rule(style, ".plan-live-backdrop")
    dialog = rule(style, ".plan-live-dialog")
    header = rule(style, ".plan-live-header")
    close = rule(style, ".plan-live-close")
    body = rule(style, ".plan-live-body")
    assert "var(--surface)" in backdrop and "transparent" in backdrop
    assert "92vw" in dialog and "88vh" in dialog
    assert all(f"var(--{name})" in dialog for name in ("surface", "text", "border"))
    assert "justify-content: space-between" in header
    assert "var(--border)" in header
    assert all(f"var(--{name})" in close for name in ("surface", "text", "border"))
    assert "overflow: auto" in body
    assert "var(--accent)" in rule(style, ".plan-live-close:focus-visible")
