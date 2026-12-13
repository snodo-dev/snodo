"""Convert plain issue text to a small, round-trippable ADF document."""

from __future__ import annotations

import re
from typing import Any


_HEADING = re.compile(r"[A-Z0-9 !\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~]{1,40}\Z")


def to_adf(text: str) -> dict[str, Any]:
    """Convert paragraphs, standalone headings and bullet lines to Jira ADF."""
    lines = text.splitlines()
    blocks: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if line.startswith("- "):
            items = []
            while i < len(lines) and lines[i].startswith("- "):
                content = [{"type": "text", "text": lines[i][2:]}] if lines[i][2:] else []
                items.append({"type": "listItem", "content": [{"type": "paragraph", "content": content}]})
                i += 1
            blocks.append({"type": "bulletList", "content": items})
            continue
        if (i == 0 or not lines[i - 1].strip()) and (i + 1 == len(lines) or not lines[i + 1].strip()) and _HEADING.fullmatch(line):
            blocks.append({"type": "heading", "attrs": {"level": 3}, "content": [{"type": "text", "text": line}]})
            i += 1
            continue
        content = []
        while i < len(lines) and lines[i].strip() and not lines[i].startswith("- "):
            if content:
                content.append({"type": "hardBreak"})
            content.append({"type": "text", "text": lines[i]})
            i += 1
        blocks.append({"type": "paragraph", "content": content})
    return {"version": 1, "type": "doc", "content": blocks}
