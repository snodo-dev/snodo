import asyncio

from textual.app import App, ComposeResult
from textual.widgets import Static

from snodo.dashboard.theme import DARK_THEME, LIGHT_THEME, register_themes, switch_theme


class ThemeTestApp(App):
    def compose(self) -> ComposeResult:
        yield Static("theme test")


def test_register_and_switch_themes() -> None:
    app = ThemeTestApp()
    register_themes(app)

    async def exercise() -> None:
        async with app.run_test():
            assert app.theme == DARK_THEME
            assert switch_theme(app) == LIGHT_THEME
            assert app.theme == LIGHT_THEME
            assert switch_theme(app) == DARK_THEME
            assert app.theme == DARK_THEME

    asyncio.run(exercise())


def test_theme_variables_resolve() -> None:
    app = ThemeTestApp()
    register_themes(app)

    async def exercise() -> None:
        async with app.run_test():
            for name in (DARK_THEME, LIGHT_THEME):
                app.theme = name
                theme = app.get_theme(name)
                for variable in ("primary", "warning", "error", "success", "surface", "panel"):
                    assert getattr(theme, variable)
                assert theme.variables["text-muted"]

    asyncio.run(exercise())
