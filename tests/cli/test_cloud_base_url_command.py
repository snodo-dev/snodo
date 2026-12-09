"""Tests for setting and resolving cloud deployment URLs."""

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
    assert "api_url overrides" in output and "https://fixed.example" in output
    assert path.read_bytes() == before
