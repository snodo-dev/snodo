"""The MCP guide tells agents how decision rules are kept and linked."""

from pathlib import Path

import pytest

from snodo.mcp.guide import guide_text, guide_topics
from snodo.mcp.tools import TOOL_REGISTRY

ROOT = Path(__file__).resolve().parents[2]


def _topic(name: str) -> str:
    assert name in guide_topics(str(ROOT))
    return guide_text(str(ROOT), set(TOOL_REGISTRY), name)


@pytest.mark.parametrize("topic", ["spec", "evolving-the-protocol"])
def test_guide_topic_names_decision_rules_section_and_commands(topic: str) -> None:
    text = _topic(topic)
    assert "`## Rules` section" in text
    assert "snodo adr rules" in text
    assert "snodo adr link" in text
    assert "agent never runs `snodo adr link`" in text
    assert "person" in text


def test_spec_topic_says_a_decision_change_also_updates_older_rules() -> None:
    text = _topic("spec")
    assert "older records" in text
    assert "same change" in text
