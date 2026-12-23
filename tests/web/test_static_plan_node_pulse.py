"""Regression contracts for position-safe running-node animations."""

import re
from pathlib import Path

STYLE = Path(__file__).parents[2] / "snodo/web/static/plan.css"


def block_after(style, pattern):
    match = re.search(pattern + r"\s*\{", style)
    assert match, pattern
    start = match.end()
    depth = 1
    for index in range(start, len(style)):
        if style[index] == "{":
            depth += 1
        elif style[index] == "}":
            depth -= 1
            if not depth:
                return style[start:index]
    raise AssertionError(f"Unclosed block: {pattern}")


def test_running_node_animations_do_not_transform():
    style = STYLE.read_text()
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", style)
    animations = []
    for selector, declarations in rules:
        if ".plan-node-running" not in selector:
            continue
        for value in re.findall(r"(?:^|;)\s*animation\s*:\s*([^;]+)", declarations):
            name = value.strip().split()[0]
            if name != "none":
                animations.append((selector.strip(), name))
                keyframes = block_after(style, rf"@keyframes\s+{re.escape(name)}")
                assert not re.search(r"\btransform\s*:", keyframes)
    assert animations
    assert all(selector == ".plan-node-running > *" for selector, _ in animations)


def test_running_group_has_no_transform_origin_or_box():
    style = STYLE.read_text()
    group = block_after(style, r"(?m)^\.plan-node-running")
    assert not re.search(r"\btransform-(?:box|origin)\s*:", group)


def test_reduced_motion_disables_child_pulse():
    style = STYLE.read_text()
    reduced = block_after(style, r"@media\s*\(prefers-reduced-motion:\s*reduce\)")
    child = block_after(reduced, r"\.plan-node-running\s*>\s*\*")
    assert re.search(r"\banimation\s*:\s*none\s*!important\s*;", child)


def test_live_indicator_keyframes_remain():
    assert block_after(STYLE.read_text(), r"@keyframes\s+plan-live-pulse")
