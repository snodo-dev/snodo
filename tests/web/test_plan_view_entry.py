"""The plan view package exposes a typed source entry for host apps."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE_DIR = ROOT / "packages" / "snodo-plan-view"
SRC = PACKAGE_DIR / "src"
ENTRY = SRC / "index.ts"
TYPES = SRC / "types.ts"
FIXTURE = PACKAGE_DIR / "test" / "fixtures" / "plan_detail_sample.json"


def _plan_js_files() -> list[str]:
    text = (SRC / "plan.js").read_text(encoding="utf-8")
    match = re.search(r"const\s+files\s*=\s*\[([^\]]*)\]", text)
    assert match is not None, "plan.js has no files array"
    return re.findall(r'"([^"]+)"', match.group(1))


def _entry_imports() -> list[str]:
    text = ENTRY.read_text(encoding="utf-8")
    return re.findall(r'^\s*import\s+"\./([^"]+)"\s*;', text, re.MULTILINE)


def _resolves_to(target: object, expected: Path) -> bool:
    if isinstance(target, str):
        return (PACKAGE_DIR / target).resolve() == expected.resolve()
    if isinstance(target, dict):
        if "." in target:
            return _resolves_to(target["."], expected)
    return False


def test_package_json_exports_typed_entry_and_stylesheet() -> None:
    data = json.loads((PACKAGE_DIR / "package.json").read_text(encoding="utf-8"))
    assert data["name"] == "@snodo/plan-view"
    assert data["private"] is True
    assert data["type"] == "module"
    assert "dependencies" not in data
    assert _resolves_to(data["main"], ENTRY)
    assert _resolves_to(data["types"], ENTRY)
    assert _resolves_to(data["exports"], ENTRY)
    assert _resolves_to(data["exports"]["./plan.css"], SRC / "plan.css")
    assert data["scripts"]["test"] == "node --test test/*.test.ts"
    assert data["scripts"]["typecheck"] == "tsc -p tsconfig.json --noEmit"
    assert "typescript" in data["devDependencies"]


def test_entry_imports_modules_in_plan_js_order() -> None:
    expected = [f"{name}.js" for name in _plan_js_files()]
    imports = _entry_imports()
    assert expected == [
        "plan-d3.js",
        "plan-timeline.js",
        "plan-layout.js",
        "plan-modal.js",
        "plan-duration.js",
        "plan-strip.js",
        "plan-render.js",
        "plan-legend.js",
        "plan-controls.js",
        "plan-now.js",
        "plan-facts.js",
    ]
    assert imports[: len(expected)] == expected
    assert imports[len(expected)] == "plan.js"
    assert "plan-live-modal.js" not in imports


def test_entry_exports_mount_functions() -> None:
    text = ENTRY.read_text(encoding="utf-8")
    assert re.search(r"export\s+function\s+mountPlanView\s*\(", text)
    assert re.search(r"export\s+function\s+mountDetail\s*\(", text)


def test_types_export_the_public_types() -> None:
    text = TYPES.read_text(encoding="utf-8")
    for name in ("PlanDetail", "PlanViewSource", "PlanViewOptions", "PlanViewHandle"):
        assert re.search(
            rf"export\s+(?:interface|type)\s+{name}\b", text
        ), f"types.ts does not export {name}"


def test_sample_fixture_is_valid_detail() -> None:
    detail = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert detail["intent"]
    assert isinstance(detail["tasks"], dict)
    assert isinstance(detail["waves"], list)
    assert len(detail["waves"]) == 2
    assert len(detail["tasks"]) == 3
    assert isinstance(detail["events"], list)
    assert detail["events"]


def test_readme_documents_mount_detail() -> None:
    readme = (PACKAGE_DIR / "README.md").read_text(encoding="utf-8")
    assert "mountDetail" in readme
    assert "window.snodoPlan" in readme
