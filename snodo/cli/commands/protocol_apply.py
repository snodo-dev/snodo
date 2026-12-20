"""Apply the operator's pending protocol edit proposal from a terminal.

FILE: snodo/cli/commands/protocol_apply.py

An agent proposes a protocol edit through the MCP tool and never writes the
protocol file (ADR 026). This module is the operator's half of that boundary:
it reads the stored proposal (never command arguments), checks the proposal's
etag against .snodo/protocol.yml, previews the edits through
``snodo.protocol_store``, shows the justification, evidence references and
the unified diff, and only after an interactive yes backs up the file, writes
the exact previewed text with the etag check, and consumes that proposal.

Applying is deliberately terminal-only and has no non-interactive bypass: the
terminal check is a barrier, not proof of a human, and requires an operator.
The command is never registered as an MCP tool.
"""

from __future__ import annotations

import sys

from snodo.infrastructure.paths import require_project_root
from snodo.protocol_proposal import (
    consume_protocol_proposal,
    read_protocol_proposal,
)
from snodo.protocol_store import (
    ProtocolBackupError,
    ProtocolEditError,
    ProtocolEtagMismatch,
    ProtocolReadError,
    ProtocolWriteError,
    backup_protocol,
    preview_protocol,
    read_protocol,
    write_protocol,
)

PROMPT = "Apply this change? [y/N]"


def _is_terminal() -> bool:
    """Return whether stdin and stdout are both attached to a terminal."""
    stdin = getattr(sys.stdin, "isatty", None)
    stdout = getattr(sys.stdout, "isatty", None)
    if not callable(stdin) or not callable(stdout):
        return False
    return bool(stdin()) and bool(stdout())


def _stale_message() -> str:
    return (
        "Error: the proposal is stale — .snodo/protocol.yml changed since it "
        "was proposed. Nothing was written."
    )


def protocol_apply_command() -> int:
    """Review, confirm, back up and apply the stored protocol edit proposal."""
    if not _is_terminal():
        print(
            "Error: snodo protocol apply needs an operator at a terminal "
            "(standard input and standard output must both be a terminal).",
            file=sys.stderr,
        )
        return 1

    project_root = require_project_root()

    proposal = read_protocol_proposal(project_root)
    if proposal is None:
        print("No pending protocol proposal to apply.", file=sys.stderr)
        return 1

    edits = proposal.get("edits")
    etag = proposal.get("etag")
    justification = proposal.get("justification")
    if (
        not isinstance(edits, list)
        or not all(isinstance(edit, dict) for edit in edits)
        or not isinstance(etag, str)
    ):
        print(
            "Error: the pending protocol proposal is malformed. Nothing was written.",
            file=sys.stderr,
        )
        return 1

    try:
        current = read_protocol(project_root)
    except ProtocolReadError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    if current.etag != etag:
        print(_stale_message(), file=sys.stderr)
        return 1

    try:
        preview = preview_protocol(project_root, etag, edits)
    except ProtocolEtagMismatch:
        print(_stale_message(), file=sys.stderr)
        return 1
    except ProtocolReadError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except ProtocolEditError as exc:
        print(
            f"Error: the proposed edits could not be applied: {exc}. "
            "Nothing was written.",
            file=sys.stderr,
        )
        return 1

    if not preview["valid"]:
        print(
            "Error: the edited protocol is invalid. Nothing was written.",
            file=sys.stderr,
        )
        for finding in preview["findings"]:
            print(
                f"  {finding['path']}: {finding['severity']}: {finding['message']}",
                file=sys.stderr,
            )
        return 1

    print("Pending protocol edit")
    print(f"Justification: {justification}")
    evidence_refs = proposal.get("evidence_refs")
    if isinstance(evidence_refs, list) and evidence_refs:
        print("Evidence references:")
        for ref in evidence_refs:
            print(f"  - {ref}")
    else:
        print("Evidence references: none")
    print()
    if preview["diff"]:
        print(preview["diff"], end="" if preview["diff"].endswith("\n") else "\n")
    print()

    try:
        answer = input(f"{PROMPT} ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled; nothing was written.", file=sys.stderr)
        return 1
    if answer not in {"y", "yes"}:
        print("Cancelled; nothing was written.", file=sys.stderr)
        return 1

    try:
        backup_name = backup_protocol(project_root)
    except (ProtocolReadError, ProtocolBackupError) as exc:
        print(f"Error: {exc} Nothing was written.", file=sys.stderr)
        return 1

    try:
        write_protocol(project_root, etag, preview["text"])
    except (ProtocolEtagMismatch, ProtocolWriteError) as exc:
        print(
            f"Error: {exc} A backup exists at .snodo/{backup_name}; "
            "the proposal was kept.",
            file=sys.stderr,
        )
        return 1

    if not consume_protocol_proposal(project_root, proposal):
        print(
            "Warning: the proposal changed while it was being applied and was "
            "left in place.",
            file=sys.stderr,
        )
    print(f"Applied the protocol change. Backup: {backup_name}")
    return 0


apply_protocol_command = protocol_apply_command
