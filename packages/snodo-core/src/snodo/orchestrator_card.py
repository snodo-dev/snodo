"""Build an A2A-shaped description of a registered orchestrator.

Registered orchestrators are reached through snodo's mailbox rather than a
network URL, so the card carries no supported interfaces yet. It uses the A2A
Agent Card field names where they apply so a later A2A endpoint can reuse the
same shape. This module is pure: it reads no files, network, or clock and never
mutates the record it is given.
"""

from __future__ import annotations

from typing import Any


def build_agent_card(record: dict[str, Any], version: str) -> dict[str, Any]:
    """Return an Agent Card dictionary for one registered orchestrator record."""
    project_name = record["project_name"]
    return {
        "name": f"{record['name']} - {project_name}",
        "description": f"An orchestrator working on {project_name} through snodo.",
        "version": version,
        "supportedInterfaces": [],
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
        },
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [
            {
                "id": "message",
                "name": "Message",
                "description": "Receives text messages through the snodo mailbox.",
                "tags": [],
            }
        ],
        "metadata": {
            "orchestratorId": record["id"],
            "lastSeen": record["last_seen"],
        },
    }
