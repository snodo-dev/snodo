"""Pin serve --tunnel account credential resolution and refusal (Fixes #2365)."""

from types import SimpleNamespace

import pytest

from snodo.cli.commands import serve_cmd


def _patch_credential_resolution(monkeypatch, credential, is_oauth, config):
    calls = []

    def fake_resolve(loaded_config, *_args, **_kwargs):
        calls.append(loaded_config)
        return credential, is_oauth

    monkeypatch.setattr("snodo.config.ConfigManager", lambda: SimpleNamespace(load=lambda: config))
    monkeypatch.setattr(
        "snodo.infrastructure.cloud_credentials.safe_cloud_sync_credential",
        fake_resolve,
    )
    return calls


def _drive_tunnel(monkeypatch, tmp_path, credential, is_oauth, config=None):
    config = {"cloud": {"api_key": ""}} if config is None else config
    resolver_calls = _patch_credential_resolution(monkeypatch, credential, is_oauth, config)
    project_root = tmp_path / "project"
    protocol = SimpleNamespace(initial_mode="all")
    args = SimpleNamespace(
        protocol=str(project_root / ".snodo" / "protocol.yml"),
        mode=None,
        transport="streamable-http",
        tunnel_transport="ws",
        auth=None,
        port=8000,
        delete=False,
        rotate=False,
        verbose=False,
        public_url=False,
    )
    monkeypatch.setattr(serve_cmd, "_derive_project_root", lambda _: str(project_root))
    monkeypatch.setattr(serve_cmd, "_load_tunnel_config", lambda _: {})
    monkeypatch.setattr(serve_cmd, "_choose_serve_port", lambda port: port)
    monkeypatch.setattr(serve_cmd, "_save_tunnel_config", lambda _, _saved: None)
    monkeypatch.setattr(serve_cmd, "_wait_for_server_bind", lambda _: False)
    monkeypatch.setattr(serve_cmd, "_terminate_process_group", lambda *_: None)
    monkeypatch.setattr(serve_cmd, "_check_cloudflared", lambda: True)
    monkeypatch.setattr(serve_cmd, "_deprovision_tunnel", lambda *_: True)
    import snodo.infrastructure.cloud_relay as cloud_relay

    monkeypatch.setattr(cloud_relay, "machine_id", lambda: "machine-123")
    provision_calls = []

    def fake_provision(api_key, *call_args, **call_kwargs):
        provision_calls.append(
            SimpleNamespace(api_key=api_key, args=call_args, kwargs=call_kwargs)
        )
        return {"hostname": "project-ws.snodo.dev"}

    monkeypatch.setattr(serve_cmd, "_provision_tunnel", fake_provision)
    monkeypatch.setattr(
        serve_cmd.subprocess,
        "Popen",
        lambda *_, **__: SimpleNamespace(stderr=None, returncode=1),
    )
    result = serve_cmd._run_tunnel(args, protocol, args.protocol)
    return SimpleNamespace(
        result=result,
        provision_calls=provision_calls,
        resolver_calls=resolver_calls,
    )


def test_get_snodo_api_key_prefers_oauth_credential_from_shared_resolver(monkeypatch):
    config = {"cloud": {"api_key": ""}}
    calls = _patch_credential_resolution(monkeypatch, "oauth-access-fake", True, config)

    assert serve_cmd._get_snodo_api_key() == "oauth-access-fake"
    assert calls == [config]


def test_get_snodo_api_key_returns_resolved_api_key(monkeypatch):
    config = {"cloud": {"api_key": "api-key-fake"}}
    calls = _patch_credential_resolution(monkeypatch, "api-key-fake", False, config)

    assert serve_cmd._get_snodo_api_key() == "api-key-fake"
    assert calls == [config]


def test_get_snodo_api_key_is_empty_without_credential(monkeypatch):
    config = {"cloud": {"api_key": ""}}
    calls = _patch_credential_resolution(monkeypatch, None, False, config)

    assert serve_cmd._get_snodo_api_key() == ""
    assert calls == [config]


def test_run_tunnel_passes_oauth_credential_as_provisioning_bearer(
    monkeypatch, tmp_path, capsys
):
    run = _drive_tunnel(monkeypatch, tmp_path, "oauth-access-fake", True)

    assert len(run.provision_calls) == 1
    provision = run.provision_calls[0]
    assert provision.api_key == "oauth-access-fake"
    assert provision.kwargs["tunnel_transport"] == "ws"
    output = capsys.readouterr()
    assert "oauth-access-fake" not in output.out + output.err


def test_run_tunnel_without_credential_returns_one_and_names_commands(
    monkeypatch, tmp_path, capsys
):
    run = _drive_tunnel(
        monkeypatch,
        tmp_path,
        None,
        False,
        config={"cloud": {"api_key": "api-key-fake"}},
    )

    assert run.result == 1
    assert run.provision_calls == []
    output = capsys.readouterr()
    assert "snodo cloud login" in output.err
    assert "snodo cloud connect" in output.err
    assert "api-key-fake" not in output.out + output.err


def test_credential_value_is_never_printed_by_tunnel_flow(capsys, tmp_path):
    with pytest.MonkeyPatch.context() as monkeypatch:
        _drive_tunnel(monkeypatch, tmp_path / "oauth", "oauth-access-fake", True)
        output = capsys.readouterr()
        assert "oauth-access-fake" not in output.out + output.err

    with pytest.MonkeyPatch.context() as monkeypatch:
        _drive_tunnel(
            monkeypatch,
            tmp_path / "missing",
            None,
            False,
            config={"cloud": {"api_key": "api-key-fake"}},
        )
        output = capsys.readouterr()
        assert "api-key-fake" not in output.out + output.err
