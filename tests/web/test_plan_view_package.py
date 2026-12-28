"""The dashboard plan view is generated from packages/snodo-plan-view."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE_DIR = ROOT / "packages" / "snodo-plan-view"
SRC = PACKAGE_DIR / "src"
STATIC = ROOT / "snodo" / "web" / "static"
MAKEFILE = ROOT / "Makefile"

PLAN_VIEW_FILES = (
    "plan-d3.js",
    "plan-d3.LICENSE.txt",
    "plan-layout.js",
    "plan-timeline.js",
    "plan-render.js",
    "plan-legend.js",
    "plan-controls.js",
    "plan-modal.js",
    "plan-live-modal.js",
    "plan-facts.js",
    "plan-duration.js",
    "plan-strip.js",
    "plan-now.js",
    "plan.js",
    "plan.css",
)


def _plan_ui_recipe() -> str:
    text = MAKEFILE.read_text(encoding="utf-8")
    match = re.search(r"^plan-ui:[^\n]*\n((?:\t[^\n]*\n)*)", text, re.MULTILINE)
    assert match is not None, "Makefile has no plan-ui target"
    return match.group(1)


def test_package_sources_match_static_copies() -> None:
    for name in PLAN_VIEW_FILES:
        package_file = SRC / name
        static_file = STATIC / name
        assert package_file.is_file(), f"missing package file {package_file}"
        assert static_file.is_file(), f"missing static file {static_file}"
        assert package_file.read_bytes() == static_file.read_bytes(), (
            f"{name} differs between packages/snodo-plan-view/src and snodo/web/static; "
            "run `make plan-ui`"
        )


def test_package_json_declares_private_module() -> None:
    data = json.loads((PACKAGE_DIR / "package.json").read_text(encoding="utf-8"))
    assert data["name"] == "@snodo/plan-view"
    assert data["private"] is True
    assert data["type"] == "module"


def test_makefile_plan_ui_copies_every_file_explicitly() -> None:
    recipe = _plan_ui_recipe()
    for name in PLAN_VIEW_FILES:
        assert name in recipe, f"plan-ui target does not copy {name}"
    assert "plans.js" not in recipe
    assert "plans.css" not in recipe


def test_package_json_version_is_0_1_1() -> None:
    data = json.loads((PACKAGE_DIR / "package.json").read_text(encoding="utf-8"))
    assert data["version"] == "0.1.1"


def test_readme_documents_bundler_safe_d3() -> None:
    readme = (PACKAGE_DIR / "README.md").read_text(encoding="utf-8")
    assert "plan-d3.js" in readme
    assert "global d3" in readme
    assert "CommonJS" in readme
    assert "AMD" in readme


def test_plan_header_never_says_intent_is_missing() -> None:
    for path in (SRC / "plan.js", STATIC / "plan.js"):
        text = path.read_text(encoding="utf-8")
        assert "This plan has no recorded intent." not in text
        assert "This intent has ${siblings.siblings.length} other plans" in text
