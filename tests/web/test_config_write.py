"""Guarded preview and save tests for dashboard user-config editing."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from snodo import config_store
from snodo.web import routes_config
from snodo.web.app import create_app
from snodo.web.projects import Project


SECRETS = (
    "sk-nearby-provider-secret",
    "https://secret-endpoint.invalid/v1",
    "https://hooks.secret.invalid/abc123",
    "alerts-secret@example.invalid",
    "cloud-token-secret-value",
    "credential-secret-value",
)


def _config_text() -> str:
    return (
        "# keep this top comment\n"
        "model_selection:\n"
        "  selector: jev\n"
        "  objective: cost\n"
        "  applied_to: [coder]\n"
        "  scorer: shadow\n"
        "llm:\n"
        "  coder:\n"
        "    max_tool_turns: 6  # keep inline\n"
        "    timeout_seconds: 1800\n"
        "    silence_timeout_seconds: 120\n"
        "  validator:\n"
        "    max_tool_turns: 4\n"
        "providers:\n"
        "  openai:\n"
        f"    api_key: {SECRETS[0]}\n"
        f"    base_url: {SECRETS[1]}\n"
        "notifications:\n"
        "  targets:\n"
        f"    - url: {SECRETS[2]}\n"
        f"      address: {SECRETS[3]}\n"
        "cloud:\n"
        f"  api_key: {SECRETS[4]}\n"
        "credentials:\n"
        "  jira:\n"
        f"    api_key: {SECRETS[5]}\n"
    )


def _setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str | None = None):
    home = tmp_path / "home"
    home.mkdir()
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    monkeypatch.setenv("SNODO_HOME", str(home))
    path = home / "config.yml"
    original = _config_text() if text is None else text
    path.write_text(original, encoding="utf-8")
    app = create_app([Project("demo", project_dir)])
    client = TestClient(app, base_url="http://localhost")
    data = client.get("/api/config").json()
    if not data.get("available"):
        data = {
            "etag": hashlib.sha256(path.read_bytes()).hexdigest(),
            "page_token": app.state.page_token,
        }
    return client, path, original, data, project_dir


def _edit(path: str = "llm.coder.max_tool_turns", value: int = 15) -> dict:
    return {"path": path, "value": value}


def _backups(path: Path) -> list[Path]:
    return sorted(path.parent.glob("config.yml.bak-*"))


def test_preview_is_non_writing_and_returns_only_changed_allowlisted_lines(
    tmp_path, monkeypatch
):
    client, path, original, data, _ = _setup(tmp_path, monkeypatch)

    response = client.post(
        "/api/config/preview",
        json={"etag": data["etag"], "edits": [_edit()]},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    assert body["changes"] == [
        {"path": "llm.coder.max_tool_turns", "before": 6, "after": 15}
    ]
    assert "text" not in body
    diff_lines = body["diff"].splitlines()
    assert diff_lines[0] == "--- config.yml"
    assert diff_lines[1] == "+++ config.yml"
    removed = [line for line in diff_lines if line.startswith("-") and not line.startswith("---")]
    added = [line for line in diff_lines if line.startswith("+") and not line.startswith("+++")]
    assert len(removed) == 1 and len(added) == 1
    assert "max_tool_turns: 6" in removed[0]
    assert "max_tool_turns: 15" in added[0]
    assert "# keep this top comment" not in body["diff"]
    assert "timeout_seconds" not in body["diff"]
    for secret in SECRETS:
        assert secret not in response.text
    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []


@pytest.mark.parametrize(
    "edit",
    [
        {"path": "llm.coder.model", "value": 15},
        {"path": "providers.openai.api_key", "value": 15},
        {"path": "llm.coder.max_tool_turns", "value": "15"},
        {"path": "llm.coder.max_tool_turns", "value": True},
        {"path": "llm.coder.max_tool_turns", "value": 0},
        {"path": "llm.coder.max_tool_turns", "value": 201},
        {"path": "llm.validator.max_tool_turns", "value": 201},
        {"path": "llm.coder.timeout_seconds", "value": 0},
        {"path": "llm.coder.max_tool_turns", "value": 15, "secret": "value"},
    ],
)
def test_preview_and_save_refuse_invalid_edits(tmp_path, monkeypatch, edit):
    client, path, original, data, _ = _setup(tmp_path, monkeypatch)
    preview = client.post(
        "/api/config/preview",
        json={"etag": data["etag"], "edits": [edit]},
    )
    assert preview.status_code == 422
    assert isinstance(preview.json().get("error"), str)
    assert "text" not in preview.json()
    save = client.post(
        "/api/config/save",
        json={
            "etag": data["etag"],
            "edits": [edit],
            "page_token": data["page_token"],
        },
    )
    assert save.status_code == 422
    assert isinstance(save.json().get("error"), str)
    assert "text" not in save.json()
    for response in (preview, save):
        for secret in SECRETS:
            assert secret not in response.text
    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []


def test_stale_etag_returns_409_on_preview_and_save_without_writing(
    tmp_path, monkeypatch
):
    client, path, original, data, _ = _setup(tmp_path, monkeypatch)
    path.write_text(original + "# external change\n", encoding="utf-8")
    changed = path.read_text(encoding="utf-8")

    preview = client.post(
        "/api/config/preview",
        json={"etag": data["etag"], "edits": [_edit()]},
    )
    save = client.post(
        "/api/config/save",
        json={
            "etag": data["etag"],
            "edits": [_edit()],
            "page_token": data["page_token"],
        },
    )

    assert preview.status_code == 409
    assert save.status_code == 409
    assert path.read_text(encoding="utf-8") == changed
    assert _backups(path) == []


def test_save_requires_page_token(tmp_path, monkeypatch):
    client, path, original, data, _ = _setup(tmp_path, monkeypatch)
    body = {"etag": data["etag"], "edits": [_edit()]}
    for token_body in (
        body,
        {**body, "page_token": "wrong"},
        {**body, "page_token": "é"},
        {**body, "page_token": 123},
    ):
        response = client.post("/api/config/save", json=token_body)
        assert response.status_code == 403
        assert response.json() == {"error": "Invalid page token."}
    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []


def test_post_security_guards(tmp_path, monkeypatch):
    client, path, original, data, _ = _setup(tmp_path, monkeypatch)
    body = {
        "etag": data["etag"],
        "edits": [_edit()],
        "page_token": data["page_token"],
    }
    assert client.post(
        "/api/config/save", json=body, headers={"origin": "http://evil.example"}
    ).status_code == 403
    assert client.post(
        "/api/config/preview", json=body, headers={"origin": "http://evil.example"}
    ).status_code == 403
    assert client.post(
        "/api/config/save", content="{}", headers={"content-type": "text/plain"}
    ).status_code == 415
    assert client.post(
        "/api/config/save", json=body, headers={"host": "evil.example"}
    ).status_code == 400
    assert client.post(
        "/api/config/preview", json=body, headers={"host": "evil.example"}
    ).status_code == 400
    assert client.post("/api/projects", json={}).status_code == 405
    assert client.post("/api/config/restore", json={}).status_code == 405
    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []


def test_oversized_bodies_return_413_before_parsing(tmp_path, monkeypatch):
    client, path, original, data, _ = _setup(tmp_path, monkeypatch)
    oversized = b'{"padding": "' + b"x" * (routes_config.MAX_BODY_BYTES + 1) + b'"}'
    assert len(oversized) > routes_config.MAX_BODY_BYTES
    headers = {"content-type": "application/json"}
    assert client.post(
        "/api/config/preview", content=oversized, headers=headers
    ).status_code == 413
    assert client.post(
        "/api/config/save", content=oversized, headers=headers
    ).status_code == 413
    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"edits": []},
        {"etag": 1, "edits": []},
        {"etag": "abc", "edits": "nope"},
        {"etag": "abc", "edits": ["nope"]},
    ],
)
def test_malformed_preview_input_returns_400(tmp_path, monkeypatch, payload):
    client, path, original, data, _ = _setup(tmp_path, monkeypatch)
    if isinstance(payload, dict) and "etag" in payload and payload["etag"] == "abc":
        payload = {**payload, "etag": data["etag"]}
    response = client.post("/api/config/preview", json=payload)
    assert response.status_code == 400
    assert isinstance(response.json().get("error"), str)
    assert path.read_text(encoding="utf-8") == original


def test_save_preserves_comments_secrets_backup_and_modes(tmp_path, monkeypatch):
    client, path, original, data, project_dir = _setup(tmp_path, monkeypatch)

    response = client.post(
        "/api/config/save",
        json={
            "etag": data["etag"],
            "edits": [_edit()],
            "page_token": data["page_token"],
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True
    assert body["etag"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert body["etag"] != data["etag"]
    assert body["page_token"] == data["page_token"]
    assert body["llm"]["coder"]["max_tool_turns"] == 15
    assert body["llm"]["coder"]["timeout_seconds"] == 1800
    assert body["model_selection"]["selector"] == "jev"
    assert "text" not in body
    saved = path.read_text(encoding="utf-8")
    assert saved == original.replace(
        "    max_tool_turns: 6  # keep inline\n",
        "    max_tool_turns: 15  # keep inline\n",
        1,
    )
    assert "# keep this top comment" in saved
    for secret in SECRETS:
        assert secret in saved
        assert secret not in response.text
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    backups = _backups(path)
    assert len(backups) == 1
    assert body["backup"] == backups[0].name
    assert backups[0].read_text(encoding="utf-8") == original
    assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600
    assert not (project_dir / ".snodo").exists()


def test_save_uses_store_atomic_replace(tmp_path, monkeypatch):
    client, path, original, data, _ = _setup(tmp_path, monkeypatch)
    real_replace = os.replace
    observations = []

    def observe_replace(source, destination):
        assert Path(destination) == path
        observations.append(
            (
                path.read_text(encoding="utf-8"),
                Path(source).read_text(encoding="utf-8"),
                stat.S_IMODE(Path(source).stat().st_mode),
            )
        )
        real_replace(source, destination)

    monkeypatch.setattr(routes_config.os, "replace", observe_replace)
    response = client.post(
        "/api/config/save",
        json={
            "etag": data["etag"],
            "edits": [_edit()],
            "page_token": data["page_token"],
        },
    )
    assert response.status_code == 200
    assert len(observations) == 1
    before, temporary, mode = observations[0]
    assert before == original
    assert mode == 0o600
    assert "max_tool_turns: 15" in temporary
    assert path.read_text(encoding="utf-8") == temporary


def test_invalid_candidate_returns_safe_422_without_leaking_secrets(
    tmp_path, monkeypatch
):
    secret_value = "invalid-secret-objective-value"
    text = (
        "model_selection:\n"
        "  selector: not-a-selector\n"
        f"  objective: {secret_value}\n"
        "llm:\n"
        "  coder:\n"
        "    max_tool_turns: 6\n"
        "cloud:\n"
        f"  api_key: {SECRETS[4]}\n"
    )
    client, path, original, data, _ = _setup(tmp_path, monkeypatch, text=text)

    preview = client.post(
        "/api/config/preview",
        json={"etag": data["etag"], "edits": [_edit()]},
    )
    save = client.post(
        "/api/config/save",
        json={
            "etag": data["etag"],
            "edits": [_edit()],
            "page_token": data["page_token"],
        },
    )

    assert preview.status_code == 422
    assert save.status_code == 422
    for response in (preview, save):
        body = response.json()
        assert body["valid"] is False
        assert body["findings"]
        assert isinstance(body["error"], str)
        assert "text" not in body
        assert secret_value not in response.text
        assert SECRETS[4] not in response.text
        assert str(tmp_path) not in response.text
    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []


def test_invalid_existing_yaml_returns_safe_422(tmp_path, monkeypatch):
    secret = "sk-yaml-parse-secret"
    text = (
        "providers:\n"
        "  openai:\n"
        f"    api_key: {secret}\n"
        "llm:\n"
        "  coder:\n"
        "    max_tool_turns: [unterminated\n"
    )
    client, path, original, data, _ = _setup(tmp_path, monkeypatch, text=text)

    save = client.post(
        "/api/config/save",
        json={
            "etag": data["etag"],
            "edits": [_edit()],
            "page_token": data["page_token"],
        },
    )

    assert save.status_code == 422
    assert "text" not in save.json()
    assert secret not in save.text
    assert "YAMLError" not in save.text
    assert path.read_text(encoding="utf-8") == original
    assert _backups(path) == []


def test_nearby_secret_never_appears_in_any_response(tmp_path, monkeypatch):
    secret = "sk-right-next-to-the-edit"
    text = (
        "llm:\n"
        "  coder:\n"
        "    timeout_seconds: 1800  # " + secret + "\n"
        "    max_tool_turns: 6\n"
        "  validator:\n"
        "    max_tool_turns: 4\n"
    )
    client, path, original, data, _ = _setup(tmp_path, monkeypatch, text=text)

    preview = client.post(
        "/api/config/preview",
        json={"etag": data["etag"], "edits": [_edit()]},
    )
    assert preview.status_code == 200
    assert secret not in preview.text
    save = client.post(
        "/api/config/save",
        json={
            "etag": data["etag"],
            "edits": [_edit()],
            "page_token": data["page_token"],
        },
    )
    assert save.status_code == 200
    assert secret not in save.text
    assert secret in path.read_text(encoding="utf-8")

    refused = client.post(
        "/api/config/preview",
        json={"etag": hashlib.sha256(path.read_bytes()).hexdigest(),
              "edits": [_edit(value=999)]},
    )
    assert refused.status_code == 422
    assert secret not in refused.text
    assert original not in refused.text


def test_kept_backup_has_fixed_name_mode_and_original_bytes(tmp_path, monkeypatch):
    path = tmp_path / "config.yml"
    original = _config_text().encode("utf-8")
    path.write_bytes(original)
    monkeypatch.setattr(config_store, "_utc_timestamp", lambda: "20261219T213000Z")

    name = config_store.backup_config(tmp_path, kept=True)

    assert name == "config.yml.before-pull-20261219T213000Z"
    backup = tmp_path / name
    assert backup.read_bytes() == original
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert path.read_bytes() == original


def test_kept_backup_survives_more_than_five_ordinary_backups(tmp_path, monkeypatch):
    path = tmp_path / "config.yml"
    path.write_text(_config_text(), encoding="utf-8")
    monkeypatch.setattr(config_store, "_utc_timestamp", lambda: "20261219T210000Z")
    kept = config_store.backup_config(tmp_path, kept=True)
    assert kept == "config.yml.before-pull-20261219T210000Z"
    stamps = iter(f"20261219T21100{index}Z" for index in range(7))
    monkeypatch.setattr(config_store, "_utc_timestamp", lambda: next(stamps))

    created = [config_store.backup_config(tmp_path) for _ in range(7)]

    assert kept is not None
    assert (tmp_path / kept).exists()
    remaining = sorted(entry.name for entry in tmp_path.glob("config.yml.bak-*"))
    assert remaining == sorted(created[-5:])
    assert len(remaining) == 5


def test_kept_backup_deletes_none_of_five_existing_ordinary_backups(
    tmp_path, monkeypatch
):
    path = tmp_path / "config.yml"
    path.write_text(_config_text(), encoding="utf-8")
    stamps = iter(f"20261219T21200{index}Z" for index in range(5))
    monkeypatch.setattr(config_store, "_utc_timestamp", lambda: next(stamps))
    existing = [config_store.backup_config(tmp_path) for _ in range(5)]
    monkeypatch.setattr(config_store, "_utc_timestamp", lambda: "20261219T213000Z")

    kept = config_store.backup_config(tmp_path, kept=True)

    assert kept == "config.yml.before-pull-20261219T213000Z"
    for name in existing:
        assert name is not None
        assert (tmp_path / name).exists()
    assert len(list(tmp_path.glob("config.yml.bak-*"))) == 5
    assert (tmp_path / kept).exists()


def test_two_kept_backups_in_same_second_get_suffixes(tmp_path, monkeypatch):
    path = tmp_path / "config.yml"
    path.write_text(_config_text(), encoding="utf-8")
    monkeypatch.setattr(config_store, "_utc_timestamp", lambda: "20261219T213000Z")

    first = config_store.backup_config(tmp_path, kept=True)
    second = config_store.backup_config(tmp_path, kept=True)

    assert first == "config.yml.before-pull-20261219T213000Z"
    assert second == "config.yml.before-pull-20261219T213000Z-1"
    for name in (first, second):
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600


def test_kept_backup_returns_none_when_config_missing(tmp_path):
    assert config_store.backup_config(tmp_path, kept=True) is None
    assert list(tmp_path.iterdir()) == []
