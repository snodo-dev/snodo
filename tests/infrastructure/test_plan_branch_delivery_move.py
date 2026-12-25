"""The moved plan branch delivery module keeps the web re-export identities."""

from pathlib import Path

from snodo.infrastructure import plan_branch_delivery
from snodo.web import delivery as web_delivery


def test_web_delivery_reexports_same_objects() -> None:
    for name in ("plan_delivery", "plans_delivery", "IN_MAIN", "NOT_IN_MAIN", "NO_BRANCH"):
        assert getattr(web_delivery, name) is getattr(plan_branch_delivery, name)


def test_snapshot_plans_does_not_import_web() -> None:
    root = Path(__file__).resolve().parents[2]
    source = (root / "snodo" / "dashboard" / "snapshot_plans.py").read_text(encoding="utf-8")
    assert "snodo.web" not in source
