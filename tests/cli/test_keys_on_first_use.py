"""Starting commands create this machine's signing keys on first use.

FILE: tests/cli/test_keys_on_first_use.py

A project cloned onto another machine has no ~/.ssh/NO-AGENT keys yet.
``snodo run``, ``snodo plan run``, ``snodo queue run`` and ``snodo serve``
must create a pair once, without asking, before building the engine or the
MCP server.  Existing keys are never overwritten, a verify-only public key
stays untouched, and a private-key-only install refuses before any work.
"""

import subprocess
from pathlib import Path

import pytest

from snodo.cli.commands import plan_cmd
from snodo.cli.commands.run_cmd import RunArgs, run_command
from snodo.cli.commands.queue_run_cmd import _queue_run
from snodo.cli.main import main
from snodo.infrastructure.queue_store import QueueStore

NOTICE = "New signing keys were created for this machine."

PROTOCOL = """
protocol_id: "keys_on_first_use"
name: "Keys On First Use Protocol"
version: "1.0.0"
initial_mode: "producer"
modes:
  - mode_id: "producer"
    name: "Producer"
    tools: ["edit"]
    validators: ["quality"]
validators:
  - validator_id: "quality"
    validator_type: "quality"
    tooling:
      test_command: "true"
    criteria: ["Pass quality"]
disagreement_policy: "unanimous"
""".strip()


@pytest.fixture
def keyless_home(isolate_home, tmp_path, monkeypatch):
    """A private HOME with no signing keys, nested under the isolated home."""
    home = isolate_home / "keys-on-first-use" / tmp_path.name
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def _git(project: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=str(project), capture_output=True, check=True)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A committed Snodo project with a protocol but no snodo init state."""
    project = tmp_path / "project"
    project.mkdir()
    _git(project, "init", "-b", "main")
    _git(project, "config", "user.email", "test@test.com")
    _git(project, "config", "user.name", "Test")
    snodo_dir = project / ".snodo"
    snodo_dir.mkdir()
    (snodo_dir / "protocol.yml").write_text(PROTOCOL + "\n")
    (project / "README.md").write_text("test\n")
    _git(project, "add", ".")
    _git(project, "commit", "-m", "committed protocol")
    monkeypatch.chdir(project)
    monkeypatch.setattr(
        "snodo.infrastructure.paths.require_project_root", lambda: str(project)
    )
    monkeypatch.setattr(
        "snodo.cli.commands.queue_run_cmd.require_project_root", lambda: str(project)
    )
    return project


def _key_dir(home: Path) -> Path:
    return home / ".ssh" / "NO-AGENT"


def _assert_pair_created(home: Path) -> None:
    key_dir = _key_dir(home)
    assert (key_dir / "snodo.pem").is_file()
    assert (key_dir / "snodo.pub.pem").is_file()


def _seed_public_only(home: Path) -> tuple[Path, bytes]:
    key_dir = _key_dir(home)
    key_dir.mkdir(parents=True)
    pub = key_dir / "snodo.pub.pem"
    data = b"verify-only public key bytes\n"
    pub.write_bytes(data)
    return pub, data


def _seed_private_only(home: Path) -> tuple[Path, bytes]:
    key_dir = _key_dir(home)
    key_dir.mkdir(parents=True)
    priv = key_dir / "snodo.pem"
    data = b"private key bytes that must not change\n"
    priv.write_bytes(data)
    return priv, data


def _invoke_run(project: Path, monkeypatch, *, expect: int = 0) -> int:
    """Run ``snodo run --mock`` without needing a real LLM."""
    monkeypatch.setattr(
        "snodo.cli.commands.run_cmd._execute_task",
        lambda args, protocol, task, model: expect,
    )
    return run_command(RunArgs(description="do work", mock=True, no_isolation=True))


def _invoke_plan_run(project: Path, monkeypatch) -> int:
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan", lambda args: 0
    )
    return plan_cmd._plan_run(
        RunArgs(plan="demo", mock=True, no_isolation=True)
    )


def _invoke_queue_run(project: Path, monkeypatch) -> int:
    queue_store = QueueStore(project)
    queue_store.add("demo")
    monkeypatch.setattr(
        "snodo.cli.commands.plan_run._run_plan", lambda args: 0
    )
    return _queue_run(mock=True, non_blocking=True)


def _invoke_serve(project: Path, monkeypatch) -> int:
    protocol_path = project / ".snodo" / "protocol.yml"
    monkeypatch.setattr(
        "snodo.cli.commands.serve_cmd._run_server", lambda args, protocol: 0
    )
    return main(["serve", "--protocol", str(protocol_path)])


@pytest.mark.parametrize(
    "invoke",
    [_invoke_run, _invoke_plan_run, _invoke_queue_run, _invoke_serve],
    ids=["run", "plan-run", "queue-run", "serve"],
)
def test_each_starting_command_creates_keys(keyless_home, project, monkeypatch, invoke):
    assert not _key_dir(keyless_home).exists()

    assert invoke(project, monkeypatch) == 0

    _assert_pair_created(keyless_home)


def test_run_mock_in_committed_clone_gets_past_the_key_check(keyless_home, project, monkeypatch, capsys):
    """The real mock run reaches the engine with fresh keys in the isolated home."""
    result = main([
        "run", "--mock", "--no-isolation", "implement a small change",
    ])

    assert result == 0
    _assert_pair_created(keyless_home)
    captured = capsys.readouterr()
    assert NOTICE in captured.err
    assert NOTICE not in captured.out


@pytest.mark.parametrize(
    "invoke",
    [_invoke_run, _invoke_plan_run, _invoke_queue_run, _invoke_serve],
    ids=["run", "plan-run", "queue-run", "serve"],
)
def test_public_only_is_untouched_by_each_command(keyless_home, project, monkeypatch, invoke):
    pub, data = _seed_public_only(keyless_home)

    assert invoke(project, monkeypatch) == 0

    assert pub.read_bytes() == data
    assert not (_key_dir(keyless_home) / "snodo.pem").exists()


@pytest.mark.parametrize(
    "invoke",
    [_invoke_run, _invoke_plan_run, _invoke_queue_run, _invoke_serve],
    ids=["run", "plan-run", "queue-run", "serve"],
)
def test_private_only_refuses_without_writing(keyless_home, project, monkeypatch, capsys, invoke):
    priv, data = _seed_private_only(keyless_home)

    assert invoke(project, monkeypatch) == 1

    assert priv.read_bytes() == data
    assert not (_key_dir(keyless_home) / "snodo.pub.pem").exists()
    assert sorted(p.name for p in _key_dir(keyless_home).iterdir()) == ["snodo.pem"]
    captured = capsys.readouterr()
    assert "public key is missing" in captured.err.lower()
    assert "snodo init --force-keygen" in captured.err


def test_notice_is_one_stderr_line_only_when_keys_were_created(keyless_home, project, monkeypatch, capsys):
    assert _invoke_serve(project, monkeypatch) == 0
    first = capsys.readouterr()
    assert first.out == ""
    assert first.err == NOTICE + "\n"

    assert _invoke_serve(project, monkeypatch) == 0
    second = capsys.readouterr()
    assert second.out == ""
    assert second.err == ""


def test_unwritable_key_location_exits_one_before_server_or_engine(keyless_home, project, monkeypatch, capsys):
    (keyless_home / ".ssh").write_text("not a directory\n")
    seen = []
    monkeypatch.setattr(
        "snodo.cli.commands.serve_cmd._run_server",
        lambda args, protocol: seen.append("server") or 0,
    )

    result = main([
        "serve", "--protocol", str(project / ".snodo" / "protocol.yml"),
    ])

    assert result == 1
    assert seen == []
    captured = capsys.readouterr()
    assert "Error:" in captured.err


def test_outside_a_project_creates_no_key_folder(keyless_home, tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.chdir(outside)

    with pytest.raises(SystemExit):
        run_command(RunArgs(description="do work", mock=True))

    with pytest.raises(SystemExit):
        plan_cmd._plan_run(RunArgs(plan="demo", mock=True))

    with pytest.raises(SystemExit):
        _queue_run(mock=True)

    # serve can still be pointed at a protocol file outside a Snodo project,
    # but that must not mint machine keys for it either.
    protocol_file = outside / "protocol.yml"
    protocol_file.write_text(PROTOCOL + "\n")
    monkeypatch.setattr(
        "snodo.cli.commands.serve_cmd._run_server", lambda args, protocol: 0
    )
    assert main(["serve", "--protocol", str(protocol_file)]) == 0

    assert not _key_dir(keyless_home).exists()


def test_serve_mcp_management_creates_no_keys(keyless_home, project, monkeypatch):
    for flag in ("--mcp-list",):
        monkeypatch.setattr(
            "snodo.cli.commands.install_cmd.list_command", lambda: 0
        )
        assert main(["serve", flag]) == 0
    for flag in ("--mcp-install", "--mcp-uninstall", "--mcp-uninstall-all"):
        monkeypatch.setattr(
            "snodo.cli.commands.install_cmd.install_command", lambda args: 0
        )
        monkeypatch.setattr(
            "snodo.cli.commands.install_cmd.uninstall_command", lambda args: 0
        )
        assert main(["serve", flag]) == 0

    assert not _key_dir(keyless_home).exists()
