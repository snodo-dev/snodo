from pathlib import Path
import re


STYLESHEET = Path(__file__).parents[2] / "snodo" / "web" / "static" / "mail.css"


def test_mail_chat_selectors_are_styled() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    for selector in (
        ".mail-row", ".mail-left", ".mail-right", ".mail-bubble",
        ".mail-sender", ".mail-text", ".mail-meta", ".mail-day",
    ):
        assert re.search(rf"{re.escape(selector)}(?![\w-])", css)
    for digit in range(10):
        assert f'[data-sender$="{digit}"]' in css
    assert ':not([data-sender="0"])' in css
    assert ':not([data-sender="1"])' in css
    assert "max-width: 92%" in css
    assert re.search(r"@media\s*\(max-width:\s*560px\).*?\.mail-bubble\s*\{\s*max-width:\s*100%", css, re.S)


def test_mail_colours_use_theme_variables() -> None:
    css = STYLESHEET.read_text(encoding="utf-8")
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    # Remove var() calls, including their optional simple fallback values.
    css = re.sub(r"var\(--[\w-]+(?:\s*,\s*[^()]*)?\)", "var()", css)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", css)
    assert not re.search(r"\b(?:rgb|rgba|hsl|hsla|hwb|lab|lch|oklab|oklch)\s*\(", css, re.I)
    for value in re.findall(r"(?:^|[;{])\s*(?:color|background(?:-color)?|border(?:-(?:top|bottom|left|right|color))?)\s*:\s*([^;}]+)", css):
        words = set(re.findall(r"[a-zA-Z-]+", value))
        assert words <= {"var", "color-mix", "in", "srgb", "solid", "px"}, value
