"""Static checks that the orchestrator UI api module uses @snodo/dispatch-core."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
API = ROOT / "packages" / "snodo-orchestrator-ui" / "src" / "api.ts"
PACKAGE = "@snodo/dispatch-core"

REMOVED_DEFINITIONS = (
    r"\bfunction\s+normalizeSession\s*\(",
    r"\bfunction\s+normalizePart\s*\(",
    r"\bfunction\s+normalizeMessage\s*\(",
    r"\bfunction\s+parseEvent\s*\(",
    r"\bfunction\s+unwrapData\s*\(",
    r"\bfunction\s+unwrapList\s*\(",
    r"\bfunction\s+isPlainRecord\s*\(",
    r"\binterface\s+TextPart\b",
    r"\binterface\s+ToolPart\b",
    r"\binterface\s+Session\b",
    r"\binterface\s+Message\b",
)

PUBLIC_EXPORTS = (
    "ChatApiClient",
    "ChatApiError",
    "isStaleTokenError",
    "openEventStream",
    "normalizePermission",
    "sessionRole",
    "PAGE_TOKEN_HEADER",
    "OPENCODE_PREFIX",
    "DEFAULT_MESSAGE_LIMIT",
    "DEFAULT_SESSION_LIMIT",
    "Session",
    "Message",
    "ChatEvent",
    "OpencodeEvent",
)

DELEGATED_METHODS = (
    "listSessions",
    "sessions",
    "createSession",
    "updateSession",
    "archiveSession",
    "unarchiveSession",
    "renameSession",
    "listMessages",
    "messages",
    "sendPrompt",
    "prompt",
    "interrupt",
    "listPermissions",
    "permissions",
    "replyPermission",
    "replyToPermission",
)


def _source() -> str:
    return API.read_text(encoding="utf-8")


def _is_exported(source: str, name: str) -> bool:
    declaration = re.search(
        rf"\bexport\s+(?:declare\s+)?(?:class|function|const|let|var|interface|type|enum)\s+{re.escape(name)}\b",
        source,
    )
    if declaration is not None:
        return True
    for match in re.finditer(r"\bexport\s+(?:type\s+)?\{([^}]*)\}", source, re.S):
        for part in match.group(1).split(","):
            exported = part.strip()
            if not exported:
                continue
            if " as " in exported:
                exported = exported.split(" as ", 1)[1].strip()
            if exported == name:
                return True
    return False


def test_api_imports_dispatch_core() -> None:
    source = _source()

    assert re.search(r'\bfrom\s+["\']@snodo/dispatch-core["\']', source)
    assert re.search(r"\bimport\b", source)


def test_api_removes_local_core_definitions() -> None:
    source = _source()

    for pattern in REMOVED_DEFINITIONS:
        assert re.search(pattern, source) is None, f"local definition still present: {pattern}"


def test_api_keeps_public_exports() -> None:
    source = _source()

    for name in PUBLIC_EXPORTS:
        assert _is_exported(source, name), f"api.ts no longer exports {name}"


def test_chat_api_client_keeps_delegated_methods() -> None:
    source = _source()
    start = source.index("export class ChatApiClient")
    end = source.index("export default ChatApiClient", start)
    body = source[start:end]

    for method in DELEGATED_METHODS:
        assert re.search(rf"\b(?:async\s+)?{method}\s*\(", body), (
            f"ChatApiClient no longer has method {method}"
        )
