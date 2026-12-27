from __future__ import annotations

from copy import deepcopy

from snodo_tracker_notion.blocks import MAX_BLOCKS, blocks_match, to_blocks


def rich(content: str) -> dict:
    return {"type": "text", "text": {"content": content}}


def paragraph(*content: str) -> dict:
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {"rich_text": [rich(piece) for piece in content]},
    }


def heading(text: str) -> dict:
    return {
        "object": "block",
        "type": "heading_3",
        "heading_3": {"rich_text": [rich(text)]},
    }


def bullet(text: str) -> dict:
    return {
        "object": "block",
        "type": "bulleted_list_item",
        "bulleted_list_item": {"rich_text": [rich(text)]},
    }


def text_of(block: dict) -> str:
    payload = block[block["type"]]
    return "".join(
        item.get("plain_text", item.get("text", {}).get("content", ""))
        for item in payload["rich_text"]
    )


def read_back(block: dict) -> dict:
    """Give a block the extra metadata Notion returns when reading it back."""
    result = deepcopy(block)
    result.update({
        "id": "block-id",
        "created_time": "2026-01-01T00:00:00.000Z",
        "last_edited_time": "2026-01-02T00:00:00.000Z",
        "has_children": False,
        "archived": False,
        "in_trash": False,
    })
    for index, item in enumerate(result[result["type"]]["rich_text"]):
        item.update({
            "annotations": {
                "bold": False,
                "italic": False,
                "strikethrough": False,
                "underline": False,
                "code": False,
                "color": "default",
            },
            "plain_text": item["text"]["content"],
            "href": None,
        })
        item["text"]["link"] = None
        item["index"] = index
    return result


def test_headings_and_paragraphs():
    blocks = to_blocks("INTENT\n\nSome prose.\nContinued here.\n\nNext paragraph.")
    assert blocks == [
        heading("INTENT"),
        paragraph("Some prose.\nContinued here."),
        paragraph("Next paragraph."),
    ]


def test_heading_requires_standalone_short_upper_case_line():
    blocks = to_blocks("INTENT\nNot a standalone heading.\n\n" + "A" * 41)
    assert [block["type"] for block in blocks] == ["paragraph", "paragraph"]
    assert to_blocks("INTENT\nNot a standalone heading.") == [
        paragraph("INTENT\nNot a standalone heading.")
    ]
    assert text_of(blocks[1]) == "A" * 41


def test_bullet_lines():
    blocks = to_blocks("- First\n- Second")
    assert blocks == [bullet("First"), bullet("Second")]


def test_empty_text():
    assert to_blocks("") == []
    assert to_blocks(" \n\n") == []


def test_long_paragraph_splits_rich_text():
    source = "A" * 4500
    blocks = to_blocks(source)
    assert len(blocks) == 1
    assert blocks[0]["type"] == "paragraph"
    items = blocks[0]["paragraph"]["rich_text"]
    assert [len(item["text"]["content"]) for item in items] == [2000, 2000, 500]
    assert "".join(item["text"]["content"] for item in items) == source


def test_block_cap_and_closing_notice():
    source = "\n\n".join(f"Paragraph {index}" for index in range(600))
    blocks = to_blocks(source)
    assert len(blocks) == MAX_BLOCKS
    assert len(blocks) == 500
    assert blocks[-1]["type"] == "paragraph"
    assert "shortened" in text_of(blocks[-1]).lower()
    assert all(block["type"] == "paragraph" for block in blocks)


def test_exactly_500_blocks_is_not_shortened():
    source = "\n\n".join(f"Paragraph {index}" for index in range(MAX_BLOCKS))
    blocks = to_blocks(source)
    assert len(blocks) == MAX_BLOCKS
    assert text_of(blocks[-1]) == f"Paragraph {MAX_BLOCKS - 1}"


def test_blocks_match_ignores_read_back_metadata():
    source = "INTENT\n\nFirst line\nSecond line.\n\n- One\n- Two"
    expected = to_blocks(source)
    existing = [read_back(block) for block in expected]
    assert blocks_match(existing, expected) is True


def test_blocks_match_detects_word_change():
    source = "- First\n- Second"
    expected = to_blocks(source)
    existing = [read_back(block) for block in expected]
    existing[1]["bulleted_list_item"]["rich_text"][0]["plain_text"] = "Changed"
    existing[1]["bulleted_list_item"]["rich_text"][0]["text"]["content"] = "Changed"
    assert blocks_match(existing, expected) is False


def test_blocks_match_detects_type_change():
    expected = to_blocks("Some prose.")
    existing = [read_back(block) for block in expected]
    existing[0]["heading_3"] = existing[0].pop("paragraph")
    existing[0]["type"] = "heading_3"
    assert blocks_match(existing, expected) is False


def test_blocks_match_detects_length_change():
    expected = to_blocks("One\n\nTwo")
    assert blocks_match(expected[:1], expected) is False
