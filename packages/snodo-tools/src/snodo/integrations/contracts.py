"""Plain-data contracts describing integration categories and operations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OperationDefinition:
    """A named integration operation and its JSON Schema boundary."""

    name: str
    description: str
    arguments_schema: dict[str, Any]
    result_schema: dict[str, Any]
    external_effect: bool


@dataclass(frozen=True)
class CategoryDefinition:
    """An integration category discovered through a Python entry-point group."""

    name: str
    entry_point_group: str
    operations: tuple[OperationDefinition, ...]


class IntegrationContractError(ValueError):
    """Raised when a category or operation is absent from the contract."""


_TRACKER_SYNC = OperationDefinition(
    name="sync",
    description="Reconcile a Snodo plan with its issue tracker.",
    arguments_schema={
        "type": "object",
        "properties": {
            "plan": {"type": "string", "description": "Name of the Snodo plan."},
            "dry_run": {"type": "boolean", "default": False},
        },
        "required": ["plan"],
        "additionalProperties": False,
    },
    # Keep this shape aligned with snodo.tracker_sync.v1 in
    # docs/machine-interface.md; CLI and MCP consume the same versioned result.
    result_schema={
        "type": "object",
        "properties": {
            "schema": {"const": "snodo.tracker_sync.v1"},
            "ok": {"type": "boolean"},
            "plan": {"type": "string"},
            "tracker": {"type": "string"},
            "dry_run": {"type": "boolean"},
            "created": {"type": "integer", "minimum": 0},
            "updated": {"type": "integer", "minimum": 0},
            "unchanged": {"type": "integer", "minimum": 0},
            "failed": {"type": "integer", "minimum": 0},
            "failures": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "item": {"type": "string"},
                        "error": {"type": "string"},
                    },
                    "required": ["item", "error"],
                    "additionalProperties": False,
                },
            },
            "epic_url": {"type": ["string", "null"], "format": "uri"},
        },
        "required": [
            "schema", "ok", "plan", "tracker", "dry_run", "created",
            "updated", "unchanged", "failed", "failures", "epic_url",
        ],
        "additionalProperties": False,
    },
    external_effect=True,
)

_INTENT_PULL = OperationDefinition(
    name="pull",
    description="Read open items from an external service and record them as intents.",
    arguments_schema={
        "type": "object",
        "properties": {
            "dry_run": {"type": "boolean", "default": False},
            "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 50},
        },
        "additionalProperties": False,
    },
    result_schema={
        "type": "object",
        "properties": {
            "schema": {"const": "snodo.intent_pull.v1"},
            "ok": {"type": "boolean"},
            "dry_run": {"type": "boolean"},
            "fetched": {"type": "integer", "minimum": 0},
            "recorded": {"type": "integer", "minimum": 0},
            "superseded": {"type": "integer", "minimum": 0},
            "unchanged": {"type": "integer", "minimum": 0},
            "failed": {"type": "integer", "minimum": 0},
            "failures": {"type": "array", "items": {"type": "string"}},
            "intent_ids": {"type": "array", "items": {"type": "string"}},
        },
        "required": [
            "schema", "ok", "dry_run", "fetched", "recorded", "superseded",
            "unchanged", "failed", "failures", "intent_ids",
        ],
        "additionalProperties": False,
    },
    external_effect=False,
)

_CATEGORIES = (
    CategoryDefinition("trackers", "snodo.trackers", (_TRACKER_SYNC,)),
    CategoryDefinition("intent_sources", "snodo.intent_sources", (_INTENT_PULL,)),
)
_CATEGORY_BY_NAME = {category.name: category for category in _CATEGORIES}


def categories() -> tuple[CategoryDefinition, ...]:
    """Return all declared integration categories in stable order."""
    return _CATEGORIES


def get_category(name: str) -> CategoryDefinition:
    """Return a category by name, raising a descriptive error if unknown."""
    try:
        return _CATEGORY_BY_NAME[name]
    except KeyError:
        known = ", ".join(category.name for category in _CATEGORIES) or "none"
        raise IntegrationContractError(
            f"Unknown integration category {name!r}; known categories: {known}."
        ) from None


def get_operation(category_name: str, operation_name: str) -> OperationDefinition:
    """Return an operation from a category, with clear unknown-name errors."""
    category = get_category(category_name)
    for operation in category.operations:
        if operation.name == operation_name:
            return operation
    known = ", ".join(operation.name for operation in category.operations) or "none"
    raise IntegrationContractError(
        f"Unknown operation {operation_name!r} for integration category "
        f"{category_name!r}; known operations: {known}."
    )


def require_operation(category_name: str, declared_operation: str) -> OperationDefinition:
    """Validate a plugin-declared operation and return its contract."""
    return get_operation(category_name, declared_operation)
