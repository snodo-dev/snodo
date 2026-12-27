"""Pull open items from configured intent sources into intent records."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from snodo.infrastructure.integration_targets import load_integration_targets

_TRUNCATED = "\n[truncated]"
_SCHEMA = "snodo.intent_pull.v1"


def _redact(message: str, targets: list[dict[str, Any]]) -> str:
    secrets: set[str] = {
        value for value in os.environ.values() if value and len(value) >= 4
    }

    def collect(value: Any) -> None:
        if isinstance(value, Mapping):
            for nested in value.values():
                collect(nested)
        elif isinstance(value, (list, tuple, set)):
            for nested in value:
                collect(nested)
        elif isinstance(value, (str, int, float)) and str(value):
            secrets.add(str(value))

    for target in targets:
        collect(target.get("settings", {}))
    for secret in sorted(secrets, key=len, reverse=True):
        message = message.replace(secret, "[REDACTED]")
    return message


def _intent_text(title: str, body: str, limit: int) -> str:
    text = f"{title}\n\n{body}" if body.strip() else title
    if len(text) > limit:
        text = text[: limit - len(_TRUNCATED)] + _TRUNCATED
    return text


def _source_block(item: Any, service: str, target: str) -> dict[str, Any]:
    return {
        "service": service,
        "target": target,
        "external_id": item.external_id,
        "url": item.url,
        "fetched_at": datetime.now(UTC).isoformat(),
        "author": item.author,
        "author_role": item.author_role,
    }


def pull_intents(
    project_root: str | Path,
    targets: str | Sequence[str] | None = None,
    dry_run: bool = False,
    limit: int = 50,
) -> dict[str, Any]:
    """Pull open items from each selected configured intent source target."""
    from snodo.infrastructure.intent_store import MAX_INTENT_TEXT_LENGTH, IntentStore
    from snodo.intent_sources.registry import IntentSourceRegistry
    from snodo.integrations.dispatch import dispatch_operation

    root = Path(project_root).resolve()
    configured = load_integration_targets(root, "intent_sources")
    if not configured:
        raise ValueError(
            "No intent source integration targets are configured in the protocol's integrations section (the protocol section) or in this project's entries in the integrations file (`integrations.yml`) in the snodo home."
        )

    registry = IntentSourceRegistry()
    registry.discover_plugins()
    store = IntentStore(root)

    def perform(target: Mapping[str, Any]) -> dict[str, Any]:
        plugin = str(target["plugin"])
        name = str(target.get("name", "default"))
        source_class = registry.lookup(plugin)
        source = source_class(root, dict(target.get("settings", {})))
        items = source.list_items(limit)
        result: dict[str, Any] = {
            "schema": _SCHEMA,
            "ok": True,
            "dry_run": dry_run,
            "fetched": len(items),
            "recorded": 0,
            "superseded": 0,
            "unchanged": 0,
            "failed": 0,
            "failures": [],
            "intent_ids": [],
        }
        for item in items:
            try:
                text = _intent_text(item.title, item.body, MAX_INTENT_TEXT_LENGTH)
                existing = store.find_by_source(plugin, name, item.external_id)
                if existing is not None and existing.get("text") == text:
                    result["unchanged"] += 1
                    continue
                if dry_run:
                    if existing is None:
                        result["recorded"] += 1
                    else:
                        result["superseded"] += 1
                    continue
                record = store.record(
                    text,
                    supersedes=existing["id"] if existing is not None else None,
                    source=_source_block(item, plugin, name),
                )
                result["intent_ids"].append(record["id"])
                if existing is None:
                    result["recorded"] += 1
                else:
                    result["superseded"] += 1
            except Exception as exc:
                result["failed"] += 1
                message = _redact(f"{type(exc).__name__}: {exc}", [dict(target)])
                result["failures"].append(message)
        result["ok"] = result["failed"] == 0
        return result

    if targets is None:
        selectors: list[str | None] = [None]
    elif isinstance(targets, str):
        selectors = [targets]
    else:
        selectors = list(targets)

    results: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for selector in selectors:
        outcome = dispatch_operation(
            "intent_sources", "pull", configured, selector, perform
        )
        for entry in outcome["results"]:
            key = (str(entry["plugin"]), str(entry["name"]))
            if key in seen:
                continue
            seen.add(key)
            results.append(entry)

    for entry in results:
        if not entry["ok"]:
            message = _redact(str(entry.get("error", "target failed")), configured)
            entry["error"] = message
            entry["result"] = {
                "schema": _SCHEMA,
                "ok": False,
                "dry_run": dry_run,
                "fetched": 0,
                "recorded": 0,
                "superseded": 0,
                "unchanged": 0,
                "failed": 1,
                "failures": [message],
                "intent_ids": [],
            }
        else:
            payload = entry.get("result")
            if isinstance(payload, dict):
                payload["failures"] = [
                    _redact(failure, configured)
                    for failure in payload.get("failures", [])
                ]
                payload["ok"] = payload.get("failed", 0) == 0
    ok = all(
        entry["ok"] and (entry.get("result") or {}).get("ok", True)
        for entry in results
    )
    return {"ok": ok, "results": results}
