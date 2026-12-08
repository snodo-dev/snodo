"""Dark and light colour themes for the Snodo terminal dashboard."""

from textual.app import App
from textual.theme import Theme

DARK_THEME = "snodo-dark"
LIGHT_THEME = "snodo-light"

_THEMES = (
    Theme(
        name=DARK_THEME,
        primary="#45c6b0",
        warning="#e8b45b",
        error="#e77878",
        success="#75c995",
        foreground="#e4e9e8",
        background="#111716",
        surface="#1b2422",
        panel="#222e2b",
        dark=True,
        variables={"text-muted": "#9aa9a5"},
    ),
    Theme(
        name=LIGHT_THEME,
        primary="#087f72",
        warning="#946000",
        error="#b42332",
        success="#187344",
        foreground="#202927",
        background="#f5f8f7",
        surface="#e8efed",
        panel="#dce7e4",
        dark=False,
        variables={"text-muted": "#53635f"},
    ),
)


def register_themes(app: App) -> None:
    """Register the Snodo dark and light themes on an app."""
    for theme in _THEMES:
        app.register_theme(theme)
    app.theme = DARK_THEME


def switch_theme(app: App) -> str:
    """Switch between Snodo's dark and light themes and return the new name."""
    theme_name = LIGHT_THEME if app.theme == DARK_THEME else DARK_THEME
    app.theme = theme_name
    return theme_name
