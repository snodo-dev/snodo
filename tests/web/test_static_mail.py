from pathlib import Path
import re


STATIC = Path(__file__).parents[2] / "snodo" / "web" / "static"


def test_mail_view_is_read_only_and_renders_text() -> None:
    script = (STATIC / "mail.js").read_text(encoding="utf-8")

    assert "window.snodoViews.mail = async function" in script
    assert 'fetch("/api/mail")' in script
    assert len(re.findall(r"\bfetch\s*\(", script)) == 1
    assert not re.search(r"\bmethod\s*:", script)
    assert "innerHTML" not in script
    assert "outerHTML" not in script
    assert "insertAdjacentHTML" not in script
    assert "textContent = text" in script
    assert 'document.createElement(tag)' in script


def test_mail_stylesheet_exists() -> None:
    assert (STATIC / "mail.css").is_file()
