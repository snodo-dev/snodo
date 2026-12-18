"""Tests for protocol backup listing and guarded restore endpoints."""

import hashlib
from pathlib import Path

import yaml
from starlette.testclient import TestClient

from snodo.web.app import create_app
from snodo.web.projects import Project


def _setup(tmp_path):
    root = Path(__file__).resolve().parents[2]
    text = (root / ".snodo" / "protocol.yml").read_text(encoding="utf-8")
    path = tmp_path / ".snodo" / "protocol.yml"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    client = TestClient(create_app([Project("demo", tmp_path)]), base_url="http://localhost")
    payload = client.get("/api/protocol", params={"project": "demo"}).json()
    validator = yaml.safe_load(text)["validators"][0]
    edits = [{"validator_id": validator["validator_id"], "phase": "post_execute"}]
    return client, path, text, payload, edits


def _save(client, payload, edits):
    return client.post(
        "/api/protocol/save",
        json={
            "project": "demo",
            "etag": payload["etag"],
            "edits": edits,
            "page_token": payload["page_token"],
        },
    )


def test_save_creates_backup_and_returns_its_name(tmp_path):
    client, path, original, payload, edits = _setup(tmp_path)
    response = _save(client, payload, edits)
    assert response.status_code == 200
    backup_name = response.json()["backup"]
    assert backup_name.startswith("protocol.yml.bak-")
    assert (path.parent / backup_name).read_text(encoding="utf-8") == original
    assert response.json()["etag"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert response.json()["page_token"] == payload["page_token"]


def test_backups_endpoint_lists_backups(tmp_path):
    client, path, original, payload, edits = _setup(tmp_path)
    assert client.get("/api/protocol/backups", params={"project": "demo"}).json() == []
    saved = _save(client, payload, edits)
    backup_name = saved.json()["backup"]
    response = client.get("/api/protocol/backups", params={"project": "demo"})
    assert response.status_code == 200
    backups = response.json()
    assert [item["name"] for item in backups] == [backup_name]
    assert backups[0]["size"] == len(original.encode("utf-8"))
    assert set(backups[0]) == {"name", "size", "modified"}
    assert client.get("/api/protocol/backups").status_code == 400
    assert client.get("/api/protocol/backups", params={"project": "unknown"}).status_code == 404


def test_restore_returns_refreshed_view_and_backs_up_current_file(tmp_path):
    client, path, original, payload, edits = _setup(tmp_path)
    saved = _save(client, payload, edits)
    backup_name = saved.json()["backup"]
    saved_payload = saved.json()
    response = client.post(
        "/api/protocol/restore",
        json={
            "project": "demo",
            "name": backup_name,
            "etag": saved_payload["etag"],
            "page_token": payload["page_token"],
        },
    )
    assert response.status_code == 200
    restored = response.json()
    assert path.read_text(encoding="utf-8") == original
    assert restored["etag"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert restored["page_token"] == payload["page_token"]
    assert restored["backup"] != backup_name
    assert (path.parent / restored["backup"]).read_text(encoding="utf-8") != original


def test_restore_requires_valid_page_token(tmp_path):
    client, path, original, payload, edits = _setup(tmp_path)
    saved = _save(client, payload, edits)
    body = {
        "project": "demo",
        "name": saved.json()["backup"],
        "etag": saved.json()["etag"],
    }
    assert client.post("/api/protocol/restore", json=body).status_code == 403
    assert client.post("/api/protocol/restore", json={**body, "page_token": "wrong"}).status_code == 403
    assert client.post("/api/protocol/restore", json={**body, "page_token": "é"}).status_code == 403
    assert path.read_text(encoding="utf-8") != original
    token_body = {**body, "page_token": payload["page_token"]}
    assert client.post(
        "/api/protocol/restore", json=token_body, headers={"origin": "http://evil.example"}
    ).status_code == 403
    assert client.post(
        "/api/protocol/restore", content="{}", headers={"content-type": "text/plain"}
    ).status_code == 415
    assert client.post(
        "/api/protocol/restore", json=token_body, headers={"host": "evil.example"}
    ).status_code == 400


def test_restore_rejects_stale_etag(tmp_path):
    client, path, original, payload, edits = _setup(tmp_path)
    saved = _save(client, payload, edits)
    backup_name = saved.json()["backup"]
    stale_etag = saved.json()["etag"]
    changed = path.read_text(encoding="utf-8") + "\n# external change\n"
    path.write_text(changed, encoding="utf-8")
    response = client.post(
        "/api/protocol/restore",
        json={
            "project": "demo",
            "name": backup_name,
            "etag": stale_etag,
            "page_token": payload["page_token"],
        },
    )
    assert response.status_code == 409
    assert path.read_text(encoding="utf-8") == changed


def test_restore_rejects_backup_name_with_path_separator_and_unknown_backup(tmp_path):
    client, path, original, payload, edits = _setup(tmp_path)
    saved = _save(client, payload, edits)
    etag = saved.json()["etag"]
    for name in (
        "../protocol.yml.bak-20261217T233000Z",
        "sub/protocol.yml.bak-20261217T233000Z",
        "..\\protocol.yml.bak-20261217T233000Z",
        "protocol.yml.bak-20990101T000000Z",
    ):
        response = client.post(
            "/api/protocol/restore",
            json={
                "project": "demo",
                "name": name,
                "etag": etag,
                "page_token": payload["page_token"],
            },
        )
        assert response.status_code == 422
    assert path.read_text(encoding="utf-8") != original
