"""Static contracts for the running plan view styles."""

import re
from pathlib import Path

STYLE = Path(__file__).parents[2] / "snodo/web/static/plan.css"


def rule(style, selector):
    match = re.search(rf"^\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", style, re.M)
    assert match, selector
    return match.group(1)


def test_now_selectors_exist():
    style = STYLE.read_text()
    for name in (
        "chip", "node-running", "node-pending", "edge-flow", "now",
        "now-card", "now-title", "now-row", "now-clock",
    ):
        rule(style, f".plan-{name}")


def test_nodes_and_flow():
    style = STYLE.read_text()
    pending = rule(style, ".plan-node-pending")
    opacity = re.search(r"opacity:\s*([\d.]+)", pending)
    assert opacity and float(opacity.group(1)) < 1
    assert "stroke-dasharray:" in pending and "dashed" in pending
    assert "animation: plan-node-pulse 2s" in rule(style, ".plan-node-running > *")
    flow = rule(style, ".plan-edge-flow")
    assert "stroke-dasharray: 6 4" in flow
    assert "animation: plan-edge-flow" in flow
    assert re.search(r"@keyframes\s+plan-edge-flow\s*\{\s*to\s*\{\s*stroke-dashoffset:\s*-10", style)


def test_reduced_motion_disables_new_animations():
    style = STYLE.read_text()
    match = re.search(r"@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{(.*?)\n\}", style, re.S)
    assert match
    assert re.search(r"\.plan-node-running,\s*\.plan-edge-flow\s*\{\s*animation:\s*none\s*!important;", match.group(1))


def test_cards_and_chip_fit_their_contents():
    style = STYLE.read_text()
    assert 'content: "✓"' in rule(style, ".plan-chip::before")
    assert "overflow: hidden" in rule(style, ".plan-chip")
    assert "auto-fit" in rule(style, ".plan-now")
    assert "min-width: 0" in rule(style, ".plan-now-card")
    assert "overflow-wrap: anywhere" in rule(style, ".plan-now-card")
    assert "overflow-wrap: anywhere" in rule(style, ".plan-now-row")
    assert "font-variant-numeric: tabular-nums" in rule(style, ".plan-now-clock")


def test_new_rules_have_no_hex_colors_or_external_urls():
    style = STYLE.read_text()
    new_rules = style[style.index("\n.plan-chip {"):]
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", new_rules)
    assert not re.search(r"url\s*\(", new_rules, re.I)
