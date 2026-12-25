"""The moved sibling plan reader keeps the web re-export identity."""

from pathlib import Path

from snodo.infrastructure import plan_siblings as infrastructure_plan_siblings
from snodo.web import plan_siblings as web_plan_siblings


def test_web_plan_siblings_reexports_same_object() -> None:
    assert web_plan_siblings.sibling_plans is infrastructure_plan_siblings.sibling_plans


def test_plan_siblings_module_does_not_import_web() -> None:
    root = Path(__file__).resolve().parents[2]
    source = (
        root
        / "packages"
        / "snodo-foundation"
        / "src"
        / "snodo"
        / "infrastructure"
        / "plan_siblings.py"
    ).read_text(encoding="utf-8")
    assert "snodo.web" not in source
