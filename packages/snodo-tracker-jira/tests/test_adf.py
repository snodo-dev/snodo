from snodo_tracker_jira.adf import to_adf


def text(value):
    return {"type": "text", "text": value}


def paragraph(*content):
    return {"type": "paragraph", "content": list(content)}


def test_paragraphs_and_hard_breaks():
    assert to_adf("First line\nSecond line\n\nAnother paragraph.")["content"] == [
        paragraph(text("First line"), {"type": "hardBreak"}, text("Second line")),
        paragraph(text("Another paragraph.")),
    ]


def test_heading():
    assert to_adf("INTENT\n\nSome prose.")["content"][0] == {
        "type": "heading", "attrs": {"level": 3}, "content": [text("INTENT")],
    }
    assert to_adf("INTENT\nNot a standalone heading.")["content"][0]["type"] == "paragraph"
    assert to_adf("A" * 41)["content"][0]["type"] == "paragraph"


def test_bullets():
    assert to_adf("- First\n- Second")["content"] == [{
        "type": "bulletList", "content": [
            {"type": "listItem", "content": [paragraph(text("First"))]},
            {"type": "listItem", "content": [paragraph(text("Second"))]},
        ],
    }]


def test_empty():
    assert to_adf("") == {"version": 1, "type": "doc", "content": []}
    assert to_adf(" \n\n")["content"] == []


def test_long_spec():
    source = "A paragraph of intent.\n\n- One\n- Two\n\n" + "\n\n".join(
        f"{heading}\n\nProse for {heading}.\nMore detail."
        for heading in ("INTENT", "EVIDENCE", "WHAT IT SHOULD DO", "CONSTRAINTS", "ACCEPTANCE", "PROCESS")
    )
    content = to_adf(source)["content"]
    assert [block["type"] for block in content] == ["paragraph", "bulletList"] + ["heading", "paragraph"] * 6
    assert content[-1] == paragraph(text("Prose for PROCESS."), {"type": "hardBreak"}, text("More detail."))
