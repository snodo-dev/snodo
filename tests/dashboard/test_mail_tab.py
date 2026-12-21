"""Read-only Mail tab integration tests."""

import asyncio

from textual.widgets import Static, TabbedContent, TabPane

from snodo.dashboard.now_app import NowApp
from snodo.dashboard.help_overlay import HelpScreen


def test_mail_tab_loads_and_lists_keys(tmp_path, monkeypatch):
    roots = [tmp_path / "one", tmp_path / "two"]
    seen = []

    def build_mail(projects):
        seen.extend(project.path for project in projects)
        return {"notice": "Example mail", "orchestrators": [], "threads": []}

    monkeypatch.setattr("snodo.web.mail.build_mail", build_mail)
    monkeypatch.setattr(NowApp, "_request_snapshot", lambda self: None)

    async def run():
        app = NowApp(project_roots=[str(root) for root in roots])
        async with app.run_test() as pilot:
            app._apply_snapshot({})
            assert app.query_one("#mail", TabPane)
            assert "1-8 tabs (8 Mail)" in app.query_one("#dashboard-status", Static).render().plain
            await pilot.press("8")
            for _ in range(50):
                await pilot.pause(0.05)
                if "Example mail" in app.query_one("#mail-notice", Static).render().plain:
                    break
            assert app.query_one("#dashboard-tabs", TabbedContent).active == "mail"
            assert "Example mail" in app.query_one("#mail-notice", Static).render().plain
            assert seen == roots
            app._maybe_request_mail()
            await pilot.pause(0.05)
            assert seen == roots
            await pilot.press("?")
            help_text = " ".join(str(widget.render()) for widget in app.screen.query(".help-copy"))
            assert isinstance(app.screen, HelpScreen)
            assert "8" in help_text and "Mail" in help_text

    asyncio.run(run())


def test_mail_loader_failure_keeps_dashboard_running(tmp_path, monkeypatch):
    def fail(_projects):
        raise RuntimeError("broken")

    monkeypatch.setattr("snodo.web.mail.build_mail", fail)
    monkeypatch.setattr(NowApp, "_request_snapshot", lambda self: None)

    async def run():
        app = NowApp(str(tmp_path))
        async with app.run_test() as pilot:
            await pilot.press("8")
            for _ in range(50):
                await pilot.pause(0.05)
                if "unavailable" in app.query_one("#mail-notice", Static).render().plain:
                    break
            assert "Mail data unavailable" in app.query_one("#mail-notice", Static).render().plain
            await pilot.press("1")
            assert app.query_one("#dashboard-tabs", TabbedContent).active == "now"

    asyncio.run(run())
