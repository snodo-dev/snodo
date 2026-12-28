"""Tests for setting and resolving cloud deployment URLs."""

import pytest
import yaml
from snodo.cli.commands.cloud_base_url_cmd import cloud_set_base_url_command


def _invoke(tmp_path, monkeypatch, capsys, url="https://cloud.example/", **kwargs):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    result = cloud_set_base_url_command(url, **kwargs)
    return result, capsys.readouterr()


def test_base_write_resolves_and_reports_unset_services(tmp_path, monkeypatch, capsys):
    result, output = _invoke(tmp_path, monkeypatch, capsys)
    assert result == 0
    assert "API: https://cloud.example (source: base)" in output.out
    assert "--models-url" in output.out and "will not run" in output.out
    saved = yaml.safe_load((tmp_path / "config.yml").read_text())
    assert saved["cloud"]["base_url"] == "https://cloud.example"


def test_overrides_trailing_slash_and_loopback(tmp_path, monkeypatch, capsys):
    result, output = _invoke(tmp_path, monkeypatch, capsys, "http://[::1]:8000/", models_url="https://models.example/")
    assert result == 0
    assert "http://[::1]:8000" in output.out
    assert "https://models.example (source: own key)" in output.out


def test_rejected_urls_leave_file_unchanged(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    path = tmp_path / "config.yml"
    path.write_text("cloud:\n  api_url: https://existing.example\n")
    before = path.read_bytes()
    for url in ("http://remote.example", "https://user:pass@cloud.example", "https://cloud.example?q=x", "https://cloud.example#frag", "relative"):
        assert cloud_set_base_url_command(url) == 1
        assert path.read_bytes() == before
    assert "--url" in capsys.readouterr().err


def test_invalid_override_does_not_write(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    path = tmp_path / "config.yml"
    path.write_text("cloud: {}\n")
    before = path.read_bytes()
    assert cloud_set_base_url_command("https://cloud.example", models_url="http://remote.example") == 1
    assert path.read_bytes() == before


def test_dry_run_and_api_url_precedence(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    path = tmp_path / "config.yml"
    path.write_text("cloud:\n  api_url: https://fixed.example\n")
    before = path.read_bytes()
    assert cloud_set_base_url_command("https://cloud.example", dry_run=True) == 0
    output = capsys.readouterr().out
    assert "cloud.api_url overrides the base URL: https://fixed.example" in output.splitlines()
    assert path.read_bytes() == before


def _seed_cloud_state(home):
    import json

    (home / "cloud_oauth.json").write_text(json.dumps({"client_id": "old-client", "access_token": "old-token"}))
    (home / "cloud_sync.json").write_text(json.dumps({
        "session": {"refused": True, "refused_reason": "old", "last_synced_sequence": 9}
    }))


def test_changed_url_clears_oauth_and_refusals_but_keeps_cursors(tmp_path, monkeypatch, capsys):
    import json

    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text("cloud:\n  base_url: https://old.example\n  api_key: keep-me\n")
    _seed_cloud_state(tmp_path)
    assert cloud_set_base_url_command("https://new.example") == 0
    assert not (tmp_path / "cloud_oauth.json").exists()
    state = json.loads((tmp_path / "cloud_sync.json").read_text())
    assert state["session"] == {"refused": False, "last_synced_sequence": 9}
    assert yaml.safe_load((tmp_path / "config.yml").read_text())["cloud"]["api_key"] == "keep-me"
    output = capsys.readouterr().out
    assert "not revoked" in output and "snodo cloud connect <key>" in output


def test_keep_oauth_and_resend_history_options(tmp_path, monkeypatch, capsys):
    import json

    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text("cloud:\n  base_url: https://old.example\n")
    _seed_cloud_state(tmp_path)
    assert cloud_set_base_url_command("https://new.example", keep_oauth=True, resend_history=True) == 0
    assert json.loads((tmp_path / "cloud_oauth.json").read_text())["client_id"] == "old-client"
    state = json.loads((tmp_path / "cloud_sync.json").read_text())
    assert state["session"] == {"refused": False, "last_synced_sequence": 0}
    assert "Kept stored cloud sign-in" in capsys.readouterr().out


def test_changed_url_dry_run_does_not_change_state(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text("cloud:\n  base_url: https://old.example\n")
    _seed_cloud_state(tmp_path)
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    assert cloud_set_base_url_command("https://new.example", dry_run=True, resend_history=True) == 0
    after = {path.name: path.read_bytes() for path in tmp_path.iterdir() if path.name != ".serve_registry.lock"}
    assert after == before
    output = capsys.readouterr().out
    assert "Would clear" in output and "Would reset" in output and "connect <key>" in output


def test_unchanged_url_leaves_cloud_state_alone(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text("cloud:\n  base_url: https://same.example\n")
    _seed_cloud_state(tmp_path)
    before = {name: (tmp_path / name).read_bytes() for name in ("cloud_oauth.json", "cloud_sync.json")}
    assert cloud_set_base_url_command("https://same.example/") == 0
    assert {name: (tmp_path / name).read_bytes() for name in before} == before
    assert "left stored cloud state alone" in capsys.readouterr().out


@pytest.mark.parametrize("pids", [[123], [123, 456, 789]])
def test_changed_url_reports_running_serve_processes_without_touching_them(
    tmp_path, monkeypatch, capsys, pids
):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text("cloud:\n  base_url: https://old.example\n")
    from snodo.infrastructure import serve_registry

    calls = []
    monkeypatch.setattr(
        serve_registry,
        "list_serve_processes",
        lambda: calls.append("listed") or [{"pid": pid} for pid in pids],
    )
    assert cloud_set_base_url_command("https://new.example") == 0
    output = capsys.readouterr().out
    assert all(f"pid {pid}" in output for pid in pids)
    assert "old URLs until restarted" in output
    assert calls == ["listed"]


def test_changed_url_reports_no_running_serve_process(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text("cloud:\n  base_url: https://old.example\n")
    from snodo.infrastructure import serve_registry

    monkeypatch.setattr(serve_registry, "list_serve_processes", lambda: [])
    assert cloud_set_base_url_command("https://new.example") == 0
    assert "No running snodo serve process was found." in capsys.readouterr().out


def test_changed_url_dry_run_says_serve_process_list_would_be_shown(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text("cloud:\n  base_url: https://old.example\n")
    from snodo.infrastructure import serve_registry

    monkeypatch.setattr(serve_registry, "list_serve_processes", lambda: [{"pid": 321}])
    assert cloud_set_base_url_command("https://new.example", dry_run=True) == 0
    output = capsys.readouterr().out
    assert "Would show snodo serve processes" in output and "pid 321" in output


def test_unchanged_url_does_not_list_serve_processes(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text("cloud:\n  base_url: https://same.example\n")
    from snodo.infrastructure import serve_registry

    def unexpected():
        raise AssertionError("serve registry must not be consulted")

    monkeypatch.setattr(serve_registry, "list_serve_processes", unexpected)
    assert cloud_set_base_url_command("https://same.example") == 0
    output = capsys.readouterr().out
    assert "serve process" not in output


@pytest.mark.parametrize("replace", [False, True])
def test_store_urls_merge_or_replace(tmp_path, monkeypatch, replace):
    from snodo.cli.commands.cloud_base_url_cmd import store_cloud_service_urls

    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    path = tmp_path / "config.yml"
    original = {
        "base_url": "https://old.example", "api_url": "https://api.example",
        "lease_url": "https://lease.example", "liveness_url": "https://live.example",
        "models_url": "https://models.example", "tunnel_api_url": "https://tunnel.example",
        "oauth_metadata_url": "https://oauth.example",
        "config_api_url": "https://config.example/v1/config", "other": "preserved",
    }
    path.write_text(yaml.safe_dump({"cloud": original}))
    assert store_cloud_service_urls("https://new.example/", lease_url="https://new-lease.example/", replace=replace) == 0
    cloud = yaml.safe_load(path.read_text())["cloud"]
    assert cloud["base_url"] == "https://new.example"
    assert cloud["lease_url"] == "https://new-lease.example"
    assert cloud["other"] == "preserved"
    for key in ("api_url", "liveness_url", "models_url", "tunnel_api_url", "oauth_metadata_url", "config_api_url"):
        assert (key not in cloud) if replace else (cloud[key] == original[key])


@pytest.mark.parametrize("replace", [False, True])
@pytest.mark.parametrize("invalid_override", [False, True])
def test_store_invalid_urls_write_nothing(tmp_path, monkeypatch, capsys, replace, invalid_override):
    from snodo.cli.commands.cloud_base_url_cmd import store_cloud_service_urls

    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    path = tmp_path / "config.yml"
    path.write_text("cloud:\n  api_url: https://old.example\n")
    _seed_cloud_state(tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    bad = "https://user:secret@example.com"
    url = "https://new.example" if invalid_override else bad
    assert store_cloud_service_urls(url, models_url=bad if invalid_override else None, replace=replace) == 1
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
    output = capsys.readouterr()
    assert bad not in output.err and "secret" not in output.err


@pytest.mark.parametrize("replace", [False, True])
def test_store_dry_run_leaves_everything_unchanged(tmp_path, monkeypatch, replace):
    from snodo.cli.commands.cloud_base_url_cmd import store_cloud_service_urls
    from snodo.infrastructure import serve_registry

    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    monkeypatch.setattr(serve_registry, "list_serve_processes", lambda: [])
    (tmp_path / "config.yml").write_text("cloud:\n  base_url: https://old.example\n  models_url: https://models.example\n")
    _seed_cloud_state(tmp_path)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert store_cloud_service_urls("https://new.example", replace=replace, dry_run=True) == 0
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


@pytest.mark.parametrize("dry_run", [False, True])
def test_store_custom_next_step(tmp_path, monkeypatch, capsys, dry_run):
    from snodo.cli.commands.cloud_base_url_cmd import store_cloud_service_urls

    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text("cloud:\n  base_url: https://old.example\n")
    assert store_cloud_service_urls("https://new.example", replace=True, dry_run=dry_run,
                                    next_step_hint="sign in using your browser.") == 0
    output = capsys.readouterr().out
    assert ("Afterward, sign in using your browser." if dry_run else "Sign in using your browser.") in output
    assert "connect <key>" not in output


@pytest.mark.parametrize("changed", [False, True])
def test_replace_compares_resolved_ingest_for_state_reset(tmp_path, monkeypatch, changed):
    import json
    from snodo.cli.commands.cloud_base_url_cmd import store_cloud_service_urls

    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    old = "https://old.example" if changed else "https://new.example"
    (tmp_path / "config.yml").write_text(f"cloud:\n  base_url: https://ignored.example\n  api_url: {old}\n")
    _seed_cloud_state(tmp_path)
    before = {name: (tmp_path / name).read_bytes() for name in ("cloud_oauth.json", "cloud_sync.json")}
    assert store_cloud_service_urls("https://new.example", replace=True) == 0
    if changed:
        assert not (tmp_path / "cloud_oauth.json").exists()
        assert not json.loads((tmp_path / "cloud_sync.json").read_text())["session"]["refused"]
    else:
        assert {name: (tmp_path / name).read_bytes() for name in before} == before


def test_config_api_url_accepts_https_and_reports_own_key(tmp_path, monkeypatch, capsys):
    result, output = _invoke(
        tmp_path, monkeypatch, capsys, "https://cloud.example/",
        config_api_url="https://config.example/v1/config/",
    )
    assert result == 0
    assert "config: https://config.example/v1/config (source: own key)" in output.out
    saved = yaml.safe_load((tmp_path / "config.yml").read_text())
    assert saved["cloud"]["config_api_url"] == "https://config.example/v1/config"


def test_config_api_url_with_credentials_is_refused(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    path = tmp_path / "config.yml"
    path.write_text("cloud:\n  base_url: https://same.example\n")
    before = path.read_bytes()
    assert cloud_set_base_url_command(
        "https://same.example", config_api_url="https://user:secret@config.example/v1/config",
    ) == 1
    assert path.read_bytes() == before
    err = capsys.readouterr().err
    assert "--config-api-url" in err and "secret" not in err


def test_setting_config_api_url_leaves_cloud_state_alone(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text("cloud:\n  base_url: https://same.example\n")
    _seed_cloud_state(tmp_path)
    before = {name: (tmp_path / name).read_bytes() for name in ("cloud_oauth.json", "cloud_sync.json")}
    assert cloud_set_base_url_command(
        "https://same.example", config_api_url="https://config.example/v1/config",
    ) == 0
    assert {name: (tmp_path / name).read_bytes() for name in before} == before
    assert "left stored cloud state alone" in capsys.readouterr().out


def test_public_validate_url():
    from snodo.cli.commands.cloud_base_url_cmd import validate_url

    assert validate_url("https://example.com/", "--url") == ("https://example.com", None)
    normalized, error = validate_url("https://user:secret@example.com", "--url")
    assert normalized is None and "secret" not in error
