from pathlib import Path
import re


STYLESHEET = Path(__file__).parents[2] / "snodo" / "web" / "static" / "mail.css"


def test_mail_markdown_and_chip_selectors() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    for element in (
        "p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li",
        "blockquote", "pre", "code", "strong", "em", "a",
    ):
        assert re.search(rf"\.mail-text\s+{element}(?![\w-])", css), element
    assert re.search(r"\.mail-chip(?![\w-])\s*\{", css)
    assert ".mail-text > :first-child" in css
    assert ".mail-text > :last-child" in css


def test_mail_markdown_pre_scrolls_horizontally() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    assert re.search(r"\.mail-text\s+pre\s*\{[^}]*overflow-x\s*:\s*auto\s*;", css)
