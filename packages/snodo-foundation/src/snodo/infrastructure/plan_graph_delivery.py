"""Delivery summaries for one plan-graph task.

This module is deliberately a stub: the builder calls it for every task so a
later ticket can fill in merge, coder and validator-outcome data without
changing the graph builder.
"""

from __future__ import annotations


def delivery_for_task(project_root, plan_name, task_ref):
    """Return merge, coder and outcome data for one task; empty until filled in."""
    return {"merge_sha": None, "coder": None, "outcomes": {}}
