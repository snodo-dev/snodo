"""Compatibility re-exports for task spec helpers moved to snodo-foundation."""

from __future__ import annotations

from snodo.infrastructure.plan_task_spec import (
    MAX_SPEC_BYTES,
    TRUNCATION_MARKER,
    _NAME_PATTERN,
    _safe_name,
    read_task_spec,
)

__all__ = [
    "MAX_SPEC_BYTES",
    "TRUNCATION_MARKER",
    "_NAME_PATTERN",
    "_safe_name",
    "read_task_spec",
]
