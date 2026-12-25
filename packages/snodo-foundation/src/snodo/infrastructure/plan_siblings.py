"""Read other plans associated with a plan's intent."""

from pathlib import Path
from typing import Any

from snodo.infrastructure.intent_trace import plans_for_intent
from snodo.infrastructure.plan_branch_delivery import NO_BRANCH, plans_delivery


def sibling_plans(project_path: str | Path, plan_name: str, intent_ref: str | None) -> dict[str, Any]:
    """Return sibling plans and their delivery states, or an unknown intent result."""
    if not intent_ref:
        return {"intent_known": False, "siblings": []}
    try:
        plans = plans_for_intent(project_path, intent_ref)
        delivery = plans_delivery(project_path)
        siblings = [
            {"name": plan["name"], "status_counts": plan["status_counts"],
             "delivery": delivery.get(plan["name"], NO_BRANCH)}
            for plan in plans if plan["name"] != plan_name
        ]
        siblings.sort(key=lambda plan: plan["name"])
        return {"intent_known": True, "siblings": siblings}
    except Exception:
        return {"intent_known": False, "siblings": []}
