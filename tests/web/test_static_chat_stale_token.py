"""Contract for the dashboard chat stale-page-token handling."""

from pathlib import Path

ROOT = Path(__file__).parents[2]
SOURCE = ROOT / "packages" / "snodo-orchestrator-ui" / "src"
MESSAGE = "The chat page token is out of date. Reload this page to continue."


def test_stale_token_message_is_in_source_and_bundle() -> None:
    api = (SOURCE / "api.ts").read_text(encoding="utf-8")
    bundle = (ROOT / "snodo" / "web" / "static" / "chat.js").read_text(encoding="utf-8")

    assert MESSAGE in api
    assert MESSAGE in bundle
    assert "error.status === 403" in api


def test_stale_token_stops_all_three_background_requests() -> None:
    api = (SOURCE / "api.ts").read_text(encoding="utf-8")
    app = (SOURCE / "App.tsx").read_text(encoding="utf-8")
    questions = (SOURCE / "AskForm.tsx").read_text(encoding="utf-8")

    assert 'onConnectionState("closed", error)' in api
    assert "stopped = true" in api
    assert "selectedProjectID === null || staleToken" in app
    assert "interactive && !staleToken" in app
    assert "isStaleTokenError(error)" in questions
    assert "onStaleToken();" in questions
