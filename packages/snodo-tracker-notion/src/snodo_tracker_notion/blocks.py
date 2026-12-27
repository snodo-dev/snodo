"""Convert plain descriptions to Notion page body blocks."""

from __future__ import annotations

import re
from typing import Any


# Same standalone-heading test as the Jira ADF converter.
_HEADING = re.compile(r"[A-Z0-9 !\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~]{1,40}\Z")
MAX_TEXT_CHARS = 2000
MAX_BLOCKS = 500
_SHORTENED_NOTICE = (
    "The description was shortened to fit within Notion's 500-block limit."
)


def _rich_text(text: str) -> list[dict[str, Any]]:
    """Split text into Notion rich_text items of at most 2000 characters."""
    if not text:
        return []
    return [
        {
            "type": "text",
            "text": {"content": text[start:start + MAX_TEXT_CHARS]},
        }
        for start in range(0, len(text), MAX_TEXT_CHARS)
    ]


def _block(block_type: str, text: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": block_type,
        block_type: {"rich_text": _rich_text(text)},
    }


def to_blocks(text: str) -> list[dict[str, Any]]:
    """Convert paragraphs, standalone headings and bullet lines to Notion blocks."""
    lines = text.splitlines()
    blocks: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if line.startswith("- "):
            blocks.append(_block("bulleted_list_item", line[2:]))
            i += 1
            continue
        if (
            (i == 0 or not lines[i - 1].strip())
            and (i + 1 == len(lines) or not lines[i + 1].strip())
            and _HEADING.fullmatch(line)
        ):
            blocks.append(_block("heading_3", line))
            i += 1
            continue
        paragraph_lines: list[str] = []
        while i < len(lines) and lines[i].strip() and not lines[i].startswith("- "):
            paragraph_lines.append(lines[i])
            i += 1
        blocks.append(_block("paragraph", "\n".join(paragraph_lines)))
    if len(blocks) > MAX_BLOCKS:
        blocks = blocks[:MAX_BLOCKS - 1]
        blocks.append(_block("paragraph", _SHORTENED_NOTICE))
    return blocks


def _plain_text(block: dict[str, Any]) -> str:
    block_type = block.get("type")
    payload = block.get(block_type) if isinstance(block_type, str) else None
    if not isinstance(payload, dict):
        return ""
    rich_text = payload.get("rich_text")
    if not isinstance(rich_text, list):
        return ""
    parts: list[str] = []
    for item in rich_text:
        if not isinstance(item, dict):
            continue
        plain = item.get("plain_text")
        if isinstance(plain, str):
            parts.append(plain)
            continue
        text = item.get("text")
        if isinstance(text, dict):
            content = text.get("content")
            if isinstance(content, str):
                parts.append(content)
    return "".join(parts)


def blocks_match(
    existing: list[dict[str, Any]], expected: list[dict[str, Any]]
) -> bool:
    """Compare blocks by type and concatenated plain text, ignoring metadata."""
    if len(existing) != len(expected):
        return False
    for existing_block, expected_block in zip(existing, expected):
        if not isinstance(existing_block, dict) or not isinstance(expected_block, dict):
            return False
        if existing_block.get("type") != expected_block.get("type"):
            return False
        if _plain_text(existing_block) != _plain_text(expected_block):
            return False
    return True
