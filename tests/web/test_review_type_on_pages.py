"""The review validator type is offered by the editor and drawn by the plan view."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "snodo" / "web" / "static"
EDITOR = STATIC / "protocol-validators.js"
PACKAGE = ROOT / "packages" / "snodo-plan-view" / "src"


def _editor_types() -> list[str]:
    text = EDITOR.read_text(encoding="utf-8")
    match = re.search(r"const TYPES = \[([^\]]*)\];", text)
    assert match is not None, "editor has no validator type list"
    return json.loads("[" + match.group(1) + "]")


def test_editor_offers_every_registered_validator_type() -> None:
    from snodo.validators.registry import list_validator_types

    editor_types = _editor_types()
    assert "review" in editor_types
    for validator_type in list_validator_types():
        assert validator_type in editor_types, validator_type


def test_plan_view_has_a_visible_review_entry() -> None:
    render = (PACKAGE / "plan-render.js").read_text(encoding="utf-8")
    legend = (PACKAGE / "plan-legend.js").read_text(encoding="utf-8")
    assert '["review", "var(--plan-validator-acceptance, #6d3fb0)"]' in render
    assert '["validator: review", "validator-acceptance", "circle"]' in legend


def test_plan_view_static_copies_match_their_sources() -> None:
    for name in ("plan-render.js", "plan-legend.js"):
        source = PACKAGE / name
        copy = STATIC / name
        assert copy.read_bytes() == source.read_bytes(), name
