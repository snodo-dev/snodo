"""Static contract for the orchestrator UI chat hook using dispatch-core."""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).parents[2]
USE_CHAT = (
    ROOT / "packages" / "snodo-orchestrator-ui" / "src" / "useChat.ts"
)


def _source() -> str:
    return USE_CHAT.read_text(encoding="utf-8")


def test_chat_hook_imports_reducer_helpers_from_dispatch_core() -> None:
    source = _source()

    assert '"@snodo/dispatch-core"' in source
    assert "createChatState" in source
    assert "reduceEvent" in source


def test_chat_hook_drops_local_reducer_helpers() -> None:
    source = _source()

    for definition in (
        "function eventBelongsToSession",
        "function shouldRefresh",
        "function orderMessages",
        "function mergePermissions",
        "function overlayTextFor",
    ):
        assert definition not in source
    for setter in ("setRunning", "setDeltas", "setPermissions"):
        assert setter not in source


def test_chat_hook_keeps_public_surface() -> None:
    source = _source()

    assert re.search(r"export\s+function\s+useChat\b", source)
    assert re.search(r"export\s+type\s+ChatEventSubscriber\b", source)
    returned = re.search(r"return\s*\{([^}]*\bruntime\b[^}]*)\}", source)
    assert returned is not None
    for field in ("runtime", "permissions", "reply", "error", "agentInfo"):
        assert re.search(rf"\b{field}\b", returned.group(1))
