from pathlib import Path
import re


def test_guide_rewrites_only_resolvable_relative_doc_links(tmp_path):
    from snodo.mcp.guide import _rewrite_doc_links

    docs = tmp_path / "docs"
    source = docs / "nested" / "guide.md"
    source.parent.mkdir(parents=True)
    (docs / "outcomes.md").write_text("", encoding="utf-8")
    (docs / "providers").mkdir()
    (docs / "providers" / "anthropic.md").write_text("", encoding="utf-8")
    text = "[top](../outcomes.md) [nested](../providers/anthropic.md#key) [web](https://example.com) [anchor](#here) [missing](absent.md)"
    result = _rewrite_doc_links(text, source, docs)
    assert "[top](https://docs.snodo.dev/outcomes/)" in result
    assert "[nested](https://docs.snodo.dev/providers/anthropic/#key)" in result
    assert "[web](https://example.com)" in result
    assert "[anchor](#here)" in result
    assert "[missing](absent.md)" in result


def test_every_real_guide_doc_link_targets_docs_site():
    from snodo.mcp.guide import guide_text, guide_topics

    root = Path(__file__).parents[2]
    exposed = set()
    for topic in guide_topics(str(root)):
        text = guide_text(str(root), exposed, topic)
        for target in re.findall(r"(?<!!)\[[^\]]*\]\(([^)]+)\)", text):
            if target.lower().endswith(".md") or ".md#" in target:
                assert target.startswith("https://docs.snodo.dev/"), (topic, target)
