"""Pure orchestration for running integration operations across targets."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from snodo.integrations.contracts import get_operation


class IntegrationDispatchError(ValueError):
    """Raised when target selection cannot be resolved."""


def _target_summary(targets: Sequence[Mapping[str, Any]]) -> str:
    return ", ".join(
        f"{target.get('plugin', '<unknown>')}:{target.get('name', 'default')}"
        for target in targets
    ) or "none"


def _safe_error(exc: Exception, settings: Mapping[str, Any]) -> str:
    # Never surface a raw exception: redact every settings value, including nested ones.
    message = f"{type(exc).__name__}: {exc}"
    values: list[str] = []

    def collect(value: Any) -> None:
        if isinstance(value, Mapping):
            for item in value.values():
                collect(item)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                collect(item)
        elif isinstance(value, (str, int, float)) and str(value):
            values.append(str(value))

    collect(settings)
    for value in sorted(set(values), key=len, reverse=True):
        message = message.replace(value, "[REDACTED]")
    return message


def dispatch_operation(
    category: str,
    operation: str,
    targets: Sequence[Mapping[str, Any]],
    selector: str | None,
    perform: Callable[[Mapping[str, Any]], Any],
) -> dict[str, Any]:
    """Run a contract operation on each selected target independently.

    Target mappings may include an ``operations`` list declaring plugin-supported
    operations. This keeps plugin capability data with the target and avoids a
    dependency on tracker registries in this generic orchestration layer.
    """
    get_operation(category, operation)
    configured = list(targets)
    if selector:
        exact = ":" in selector
        matches = [
            t for t in configured
            if (selector == f"{t.get('plugin', '')}:{t.get('name', 'default')}" if exact
                else selector == str(t.get("plugin", "")) and t.get("enabled", True))
        ]
        if not matches:
            raise IntegrationDispatchError(
                f"Unknown integration target selector {selector!r}; configured targets: {_target_summary(configured)}."
            )
        selected = matches
    else:
        selected = [t for t in configured if t.get("enabled", True)]
        if not selected:
            raise IntegrationDispatchError(
                f"No enabled {category} integration targets; configure integrations in the protocol's integrations section (the protocol section) or in this project's entries in the integrations file (`integrations.yml`) in the snodo home."
            )

    results = []
    for target in selected:
        plugin = str(target.get("plugin", "<unknown>"))
        name = str(target.get("name", "default"))
        settings = target.get("settings", {})
        if not isinstance(settings, Mapping):
            settings = {}
        try:
            declared = target.get("operations")
            if declared is not None and operation not in declared:
                raise ValueError(f"Plugin {plugin!r} does not declare operation {operation!r}.")
            value = perform(target)
            results.append({"plugin": plugin, "name": name, "ok": True, "result": value})
        except Exception as exc:
            results.append({"plugin": plugin, "name": name, "ok": False, "error": _safe_error(exc, settings)})
    return {"ok": all(result["ok"] for result in results), "results": results}
