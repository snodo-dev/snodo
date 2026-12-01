from __future__ import annotations

import importlib.util
from pathlib import Path


def _marked(path: Path, topic: str, section: str, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'<!-- snodo-guide topic="{topic}" summary="{topic}" section="## {section}" -->\n\n'
        f'## {section}\n\n{body}\n', encoding="utf-8"
    )


def test_nested_guide_topics_and_same_name_files_are_addressable(tmp_path):
    from snodo.mcp.guide import guide_menu, guide_text

    docs = tmp_path / "docs"
    _marked(docs / "one" / "same.md", "first", "First", "first nested body")
    _marked(docs / "two" / "same.md", "second", "Second", "second nested body")
    _marked(docs / "providers" / "anthropic.md", "providers", "Anthropic provider", "Anthropic body")

    menu = guide_menu(str(tmp_path))
    assert "`providers`" in menu
    assert "first nested body" in guide_text(str(tmp_path), set(), "first")
    assert "second nested body" in guide_text(str(tmp_path), set(), "second")
    assert "Anthropic body" in guide_text(str(tmp_path), set(), "providers")


def test_nested_marked_docs_are_listed_and_copied_without_flattening(tmp_path, monkeypatch):
    import setuptools

    setup_file = Path(__file__).parents[2] / "packages" / "snodo-mcp" / "setup.py"
    spec = importlib.util.spec_from_file_location("snodo_mcp_setup_for_test", setup_file)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setattr(setuptools, "setup", lambda **kwargs: None)
    spec.loader.exec_module(module)

    docs = tmp_path / "docs"
    _marked(docs / "a" / "guide.md", "a", "A", "body a")
    _marked(docs / "b" / "guide.md", "b", "B", "body b")
    listed = module.guide_files(docs)
    assert {path.relative_to(docs).as_posix() for path in listed} == {
        "a/guide.md", "b/guide.md"
    }

    target = tmp_path / "built" / "snodo" / "mcp" / "guide_docs"
    target.mkdir(parents=True)
    for source in listed:
        destination = target / source.relative_to(docs)
        destination.parent.mkdir(parents=True, exist_ok=True)
        module.shutil.copy2(source, destination)
    assert (target / "a" / "guide.md").read_text() == (docs / "a" / "guide.md").read_text()
    assert (target / "b" / "guide.md").read_text() == (docs / "b" / "guide.md").read_text()


def test_real_anthropic_guide_is_reachable_by_topic_and_alias():
    from snodo.mcp.guide import guide_menu, guide_text

    project_root = str(Path(__file__).parents[2])
    menu = guide_menu(project_root, set())
    for topic in ("providers", "anthropic"):
        text = guide_text(project_root, set(), topic)
        assert "Anthropic provider" in text
        assert "You need an Anthropic API key" in text
    assert "`providers`" in menu
