"""Static contracts for the plan palette and stage modal."""

import re
from pathlib import Path

STYLE = Path(__file__).parents[2] / "snodo/web/static/plan.css"
COLORS = (
    "intent", "plan", "wave", "task", "coder", "validator", "merge",
    "integration", "main", "pass", "warn", "fail",
    "validator-security", "validator-architecture", "validator-quality",
    "validator-acceptance", "validator-other",
)
MODAL_CLASSES = (
    "plan-modal-backdrop", "plan-modal", "plan-modal-header", "plan-modal-close",
    "plan-modal-body", "plan-modal-events", "plan-modal-log",
)


def test_palette_in_both_themes():
    style = STYLE.read_text()
    light, dark = style.split("@media (prefers-color-scheme: dark)", 1)
    for color in COLORS:
        declaration = rf"--plan-{color}\s*:\s*[^;]+;"
        assert re.search(declaration, light), color
        assert re.search(declaration, dark), color


def test_modal_class_rules():
    style = STYLE.read_text()
    for name in MODAL_CLASSES:
        assert re.search(rf"\.{name}\s*\{{[^}}]+\}}", style), name
