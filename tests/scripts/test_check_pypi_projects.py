"""Tests for the PyPI project release preflight; no network is used."""

import importlib.util
from pathlib import Path
from urllib.error import URLError

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_pypi_projects.py"
_spec = importlib.util.spec_from_file_location("check_pypi_projects", SCRIPT)
check = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(check)


def run_check(tmp_path, monkeypatch, statuses, acknowledged=""):
    dist = tmp_path / "dist"
    dist.mkdir()
    for name in statuses:
        (dist / f"{name.replace('-', '_')}-1.0-py3-none-any.whl").touch()
    ack = tmp_path / "ack.txt"
    ack.write_text(acknowledged, encoding="utf-8")

    def lookup(name):
        result = statuses[name]
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(check, "lookup_project", lookup)
    return check.main(["--dist", str(dist), "--acknowledged", str(ack)])


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("snodo_tracker_jira-1.0-py3-none-any.whl", "snodo-tracker-jira"),
        ("snodo_tracker_jira-1.0.tar.gz", "snodo-tracker-jira"),
        ("snodo-tracker-jira-1.0.zip", "snodo-tracker-jira"),
        ("notes.txt", None),
    ],
)
def test_distribution_name(filename, expected):
    assert check.distribution_name(filename) == expected


def test_acknowledged_parsing(tmp_path):
    path = tmp_path / "ack.txt"
    path.write_text("# comment\n  # another\n\n Snodo__Tracker.JIRA \n", encoding="utf-8")
    assert check.read_acknowledged(path) == {"snodo-tracker-jira"}


def test_existing_project_passes(tmp_path, monkeypatch):
    assert run_check(tmp_path, monkeypatch, {"snodo-core": 200}) == 0


def test_unacknowledged_missing_project_fails(tmp_path, monkeypatch, capsys):
    assert run_check(tmp_path, monkeypatch, {"snodo-tracker-jira": 404}) == 1
    out = capsys.readouterr().out
    assert "snodo-tracker-jira" in out
    assert "pending trusted publisher" in out
    assert "snodo-dev/snodo" in out and "release.yml" in out


def test_acknowledged_missing_project_passes(tmp_path, monkeypatch):
    assert run_check(tmp_path, monkeypatch, {"snodo-tracker-jira": 404}, "Snodo_Tracker.Jira\n") == 0


def test_all_missing_projects_reported(tmp_path, monkeypatch, capsys):
    assert run_check(tmp_path, monkeypatch, {"first": 404, "second": 404}) == 1
    out = capsys.readouterr().out
    assert "first" in out and "second" in out


def test_server_and_network_errors_warn(tmp_path, monkeypatch, capsys):
    assert run_check(tmp_path, monkeypatch, {"server": 500, "network": URLError("offline")}) == 0
    out = capsys.readouterr().out
    assert "Warning" in out and "server" in out and "network" in out


def test_empty_directory(tmp_path, capsys):
    assert check.main(["--dist", str(tmp_path)]) == 0
    assert "No distributions found" in capsys.readouterr().out


def test_duplicate_artifacts_checked_once(tmp_path, monkeypatch):
    (tmp_path / "snodo_core-1.0.tar.gz").touch()
    (tmp_path / "snodo_core-1.0-py3-none-any.whl").touch()
    ack = tmp_path / "ack.txt"
    ack.write_text("", encoding="utf-8")
    seen = []
    monkeypatch.setattr(check, "lookup_project", lambda name: seen.append(name) or 200)
    assert check.main(["--dist", str(tmp_path), "--acknowledged", str(ack)]) == 0
    assert seen == ["snodo-core"]
