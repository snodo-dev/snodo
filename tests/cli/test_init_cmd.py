"""Behavioral tests for snodo init CLI command (snodo/cli/commands/init_cmd.py).

FILE: tests/cli/test_init_cmd.py
"""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
import typer
import yaml

from snodo.cli.commands import PROTOCOL_TEMPLATES, list_templates
from snodo.cli.commands.init_cmd import (
    _configure_delivery,
    _configure_test_command,
    _detect_test_command,
    _select_template,
    init_command,
    register,
    _run_interactive_onboarding,
)


@pytest.mark.parametrize("choice", ["local_merge", "push_branch", "change_request", "leave_unmerged"])
def test_configure_delivery_choices_resolve_through_protocol(choice):
    from snodo.compiler.models import Protocol

    configured = _configure_delivery(SimpleNamespace(delivery=choice, yes=True), PROTOCOL_TEMPLATES["team"])
    data = yaml.safe_load(configured)
    protocol = Protocol(**data)
    expected = "leave_unmerged" if choice == "leave_unmerged" else choice
    assert protocol.delivery_for("producer") == expected


def test_configure_delivery_omission_preserves_template_default():
    from snodo.compiler.models import Protocol

    template = PROTOCOL_TEMPLATES["team"]
    configured = _configure_delivery(SimpleNamespace(yes=True), template)
    assert yaml.safe_load(configured) == yaml.safe_load(template)
    assert Protocol(**yaml.safe_load(configured)).delivery_for("producer") == "leave_unmerged"


def test_configure_delivery_rejects_invalid_value(capsys):
    with pytest.raises(SystemExit):
        _configure_delivery(SimpleNamespace(delivery="merge_now", yes=True), PROTOCOL_TEMPLATES["team"])
    assert "local_merge, push_branch, change_request, leave_unmerged" in capsys.readouterr().err


def test_configure_delivery_does_not_prompt_with_yes(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("unexpected prompt"))
    template = PROTOCOL_TEMPLATES["team"]
    assert _configure_delivery(SimpleNamespace(yes=True), template) == template


@pytest.fixture
def git_project_dir(tmp_path):
    """Fixture providing a git-initialized temporary directory."""
    subprocess.run(["git", "init"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), capture_output=True, check=True)
    readme = tmp_path / "README.md"
    readme.write_text("test project")
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=str(tmp_path), capture_output=True, check=True)
    return tmp_path


# ============================================================================
# 1. Command Registration
# ============================================================================

def test_init_register():
    """register() registers top-level init command on typer App."""
    app = typer.Typer()
    register(app)
    command_names = [cmd.name or cmd.callback.__name__ for cmd in app.registered_commands]
    assert "init" in command_names


def test_interactive_onboarding_composes_existing_commands(monkeypatch, tmp_path):
    calls = []
    answers = iter([True, True, True, True])
    monkeypatch.setattr("snodo.cli.commands.init_cmd.typer.confirm", lambda *a, **k: next(answers))
    monkeypatch.setattr("snodo.cli.commands.init_cmd._detect_test_command", lambda root: "pytest")
    monkeypatch.setattr("snodo.cli.commands.survey_cmd.survey_command", lambda args: calls.append("survey"))
    monkeypatch.setattr("snodo.cli.commands.intake_cmd.intake_command", lambda args: calls.append("intake"))
    monkeypatch.setattr("snodo.cli.commands.ready_cmd.ready_command", lambda args: calls.append("ready"))

    _run_interactive_onboarding(tmp_path)

    assert calls == ["survey", "intake", "ready"]


def test_interactive_onboarding_skipped_steps_do_not_run(monkeypatch, tmp_path):
    calls = []
    answers = iter([True, False, False, False])
    monkeypatch.setattr("snodo.cli.commands.init_cmd.typer.confirm", lambda *a, **k: next(answers))
    monkeypatch.setattr("snodo.cli.commands.init_cmd._detect_test_command", lambda root: None)
    monkeypatch.setattr("snodo.cli.commands.survey_cmd.survey_command", lambda args: calls.append("survey"))
    monkeypatch.setattr("snodo.cli.commands.intake_cmd.intake_command", lambda args: calls.append("intake"))
    monkeypatch.setattr("snodo.cli.commands.ready_cmd.ready_command", lambda args: calls.append("ready"))

    _run_interactive_onboarding(tmp_path)

    assert calls == []


# ============================================================================
# 2. Defect Fix: _select_template Prompt Abort & Non-Interactive Behavior
# ============================================================================

def test_select_template_keyboard_interrupt_aborts(capsys, monkeypatch):
    """KeyboardInterrupt (Ctrl-C) at template prompt aborts without selecting team default."""
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt="": (_ for _ in ()).throw(KeyboardInterrupt))

    args = SimpleNamespace(template=None)
    with pytest.raises(SystemExit) as exc:
        _select_template(args)

    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "Aborted: initialization cancelled." in err


def test_select_template_eof_in_non_interactive_context(capsys, monkeypatch):
    """EOF in non-interactive context refuses silently choosing a default template."""
    monkeypatch.setattr("builtins.input", lambda prompt="": (_ for _ in ()).throw(EOFError))

    args = SimpleNamespace(template=None)
    with pytest.raises(SystemExit) as exc:
        _select_template(args)

    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "--template option is required in a non-interactive context" in err
    assert "Available templates:" in err
    for template_name in list_templates():
        assert template_name in err


# ============================================================================
# 3. Shipped Templates & Unknown Template Flags
# ============================================================================

@pytest.mark.parametrize("template_name", list_templates())
def test_init_command_with_all_shipped_templates(template_name, git_project_dir, monkeypatch, capsys):
    """init_command succeeds for every shipped protocol template."""
    monkeypatch.chdir(git_project_dir)

    args = SimpleNamespace(
        template=template_name,
        force=False,
        mode=None,
        project_id=None,
        force_keygen=False,
        yes=True,
        no_input=False,
        test_command=None,
    )

    res = init_command(args)
    assert res == 0

    snodo_dir = git_project_dir / ".snodo"
    assert snodo_dir.is_dir()
    protocol_file = snodo_dir / "protocol.yml"
    assert protocol_file.exists()

    data = yaml.safe_load(protocol_file.read_text())
    assert isinstance(data, dict)
    from snodo.version import __version__
    from snodo.protocols import load_protocol
    assert data["metadata"]["template_name"] == template_name
    assert data["metadata"]["snodo_version"] == __version__
    assert load_protocol(protocol_file) is not None

    out = capsys.readouterr().out
    assert "Snodo initialized successfully!" in out
    assert "Configure provider credentials" in out
    assert "snodo config add <provider> <key>" in out


def test_init_command_unknown_template(git_project_dir, monkeypatch, capsys):
    """init_command with an unknown --template exits non-zero and lists available templates."""
    monkeypatch.chdir(git_project_dir)

    args = SimpleNamespace(
        template="nonexistent_template_xyz",
        force=False,
        mode=None,
        project_id=None,
        force_keygen=False,
        yes=True,
        no_input=False,
        test_command=None,
    )

    with pytest.raises(SystemExit) as exc:
        init_command(args)

    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "Error: Unknown template 'nonexistent_template_xyz'." in err
    assert "Available templates:" in err
    assert not (git_project_dir / ".snodo").exists()


# ============================================================================
# 4. Overwrite Protection (--force)
# ============================================================================

def test_init_command_existing_snodo_dir_without_force(git_project_dir, monkeypatch, capsys):
    """init_command fails when .snodo/ already exists without --force."""
    monkeypatch.chdir(git_project_dir)
    (git_project_dir / ".snodo").mkdir()

    args = SimpleNamespace(
        template="solo",
        force=False,
        yes=True,
    )

    res = init_command(args)
    assert res == 1
    err = capsys.readouterr().err
    assert "Error: .snodo/ already exists. Use --force to overwrite." in err


def test_init_command_existing_snodo_dir_with_force(git_project_dir, monkeypatch, capsys):
    """init_command succeeds over existing .snodo/ directory when --force is supplied."""
    monkeypatch.chdir(git_project_dir)
    (git_project_dir / ".snodo").mkdir()

    args = SimpleNamespace(
        template="solo",
        force=True,
        mode=None,
        project_id=None,
        force_keygen=False,
        yes=True,
        no_input=False,
        test_command=None,
    )

    res = init_command(args)
    assert res == 0
    out = capsys.readouterr().out
    assert "Warning: Overwriting existing .snodo/ directory" in out
    assert "Snodo initialized successfully!" in out


# ============================================================================
# 5. Marker File Test Command Auto-Detection
# ============================================================================

@pytest.mark.parametrize(
    "marker_file,expected_cmd",
    [
        ("package.json", "npm test"),
        ("pyproject.toml", "pytest"),
        ("setup.py", "pytest"),
        ("setup.cfg", "pytest"),
        ("Cargo.toml", "cargo test"),
        ("Makefile", "make test"),
        ("go.mod", "go test ./..."),
    ],
)
def test_detect_test_command_rules(marker_file, expected_cmd, tmp_path):
    """_detect_test_command resolves correct command for each project marker file."""
    (tmp_path / marker_file).write_text(
        '{"scripts":{"test":"vitest"}}' if marker_file == "package.json" else "marker content"
    )
    detected = _detect_test_command(tmp_path)
    assert detected == expected_cmd


def test_detect_test_command_none(tmp_path):
    """_detect_test_command returns None when no marker files exist."""
    assert _detect_test_command(tmp_path) is None


@pytest.mark.parametrize("lockfile,manager", [("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun")])
def test_detect_node_test_command_uses_package_manager(tmp_path, lockfile, manager):
    (tmp_path / "package.json").write_text('{"scripts":{"test":"vitest run"}}')
    (tmp_path / lockfile).touch()
    assert _detect_test_command(tmp_path) == f"{manager} test"


def test_configure_test_command_injection(tmp_path):
    """_configure_test_command injects detected test command into quality validator."""
    (tmp_path / "package.json").write_text('{"scripts":{"test":"jest"}}')
    template_raw = PROTOCOL_TEMPLATES["solo"]

    args = SimpleNamespace(test_command=None, yes=True)
    configured = _configure_test_command(args, template_raw, tmp_path)

    data = yaml.safe_load(configured)
    quality_v = next(v for v in data["validators"] if v.get("validator_id") == "quality")
    assert quality_v["tooling"]["test_command"] == "npm test"


# ============================================================================
# 6. RS256 Keypair Generation
# ============================================================================

@pytest.fixture
def init_key_home(isolate_home, tmp_path, monkeypatch):
    """Isolate HOME for one init test and return its NO-AGENT key directory."""
    home = isolate_home / "init-key-cases" / tmp_path.name
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home / ".ssh" / "NO-AGENT"


def _init_args(*, force_keygen=False):
    return SimpleNamespace(
        template="solo",
        force=False,
        mode=None,
        project_id=None,
        force_keygen=force_keygen,
        yes=True,
        no_input=False,
        test_command=None,
    )


def _key_pems():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_pem = private.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return priv_pem, pub_pem


def _seed_keys(key_dir: Path, state: str):
    """Populate key_dir with the named signing-key state and return its PEMs."""
    key_dir.mkdir(parents=True, exist_ok=True)
    priv_pem, pub_pem = _key_pems()
    priv_path = key_dir / "snodo.pem"
    pub_path = key_dir / "snodo.pub.pem"
    if state in ("pair", "private_only"):
        priv_path.write_bytes(priv_pem)
    if state in ("pair", "public_only"):
        pub_path.write_bytes(pub_pem)
    return priv_path, pub_path, priv_pem, pub_pem


def test_init_command_generates_signing_keys(git_project_dir, init_key_home, monkeypatch, capsys):
    """init_command generates and reports a new RS256 signing keypair."""
    monkeypatch.chdir(git_project_dir)

    res = init_command(_init_args())

    assert res == 0
    out = capsys.readouterr().out
    assert "RS256 keypair generated:" in out
    assert f"  Private: {init_key_home / 'snodo.pem'}" in out
    assert f"  Public:  {init_key_home / 'snodo.pub.pem'}" in out
    assert (init_key_home / "snodo.pem").exists()
    assert (init_key_home / "snodo.pub.pem").exists()


def test_init_command_generates_new_signing_keypair(git_project_dir, init_key_home, monkeypatch, capsys):
    """With no keys present, init creates and reports a new pair."""
    monkeypatch.chdir(git_project_dir)

    res = init_command(_init_args())

    assert res == 0
    out = capsys.readouterr().out
    assert "RS256 keypair generated:" in out
    assert f"  Private: {init_key_home / 'snodo.pem'}" in out
    assert f"  Public:  {init_key_home / 'snodo.pub.pem'}" in out
    assert (init_key_home / "snodo.pem").exists()
    assert (init_key_home / "snodo.pub.pem").exists()


def test_init_command_reports_existing_signing_keypair(git_project_dir, init_key_home, monkeypatch, capsys):
    """With both key files present, init reports the existing pair."""
    from snodo.infrastructure.signing_keys import generate_keypair

    monkeypatch.chdir(git_project_dir)
    generate_keypair()

    res = init_command(_init_args())

    assert res == 0
    out = capsys.readouterr().out
    assert "Using existing RS256 keypair:" in out
    assert "RS256 keypair generated:" not in out
    assert f"  Private: {init_key_home / 'snodo.pem'}" in out
    assert f"  Public:  {init_key_home / 'snodo.pub.pem'}" in out


def test_init_command_keeps_public_only_signing_key(git_project_dir, init_key_home, monkeypatch, capsys):
    """With only the public key present, init keeps it and never claims to sign."""
    monkeypatch.chdir(git_project_dir)
    priv_path, pub_path, _, pub_pem = _seed_keys(init_key_home, "public_only")

    res = init_command(_init_args())

    assert res == 0
    out = capsys.readouterr().out
    assert "public key" in out
    assert "check approvals" in out
    assert "cannot sign" in out
    assert "RS256 keypair generated:" not in out
    assert "Using existing RS256 keypair:" not in out
    assert "Private:" not in out
    assert str(priv_path) not in out
    assert not priv_path.exists()
    assert pub_path.read_bytes() == pub_pem


def test_init_command_warns_on_private_only_signing_key(git_project_dir, init_key_home, monkeypatch, capsys):
    """With only the private key present, init succeeds with the clear warning."""
    monkeypatch.chdir(git_project_dir)
    priv_path, pub_path, priv_pem, _ = _seed_keys(init_key_home, "private_only")

    res = init_command(_init_args())

    assert res == 0
    captured = capsys.readouterr()
    assert "Warning: Could not generate signing keys:" in captured.err
    assert "public key is missing" in captured.err.lower()
    assert "snodo init --force-keygen" in captured.err
    assert "RS256 keypair generated:" not in captured.out
    assert "Using existing RS256 keypair:" not in captured.out
    assert "Private:" not in captured.out
    assert priv_path.read_bytes() == priv_pem
    assert not pub_path.exists()


@pytest.mark.parametrize("state", ["empty", "public_only", "private_only", "pair"])
def test_init_command_force_keygen_creates_new_pair(
    state, git_project_dir, init_key_home, monkeypatch, capsys
):
    """--force-keygen writes a new reported pair whatever keys were present."""
    monkeypatch.chdir(git_project_dir)
    if state != "empty":
        _seed_keys(init_key_home, state)

    res = init_command(_init_args(force_keygen=True))

    assert res == 0
    out = capsys.readouterr().out
    assert "RS256 keypair generated:" in out
    assert "Using existing RS256 keypair:" not in out
    assert f"  Private: {init_key_home / 'snodo.pem'}" in out
    assert f"  Public:  {init_key_home / 'snodo.pub.pem'}" in out
    assert (init_key_home / "snodo.pem").exists()
    assert (init_key_home / "snodo.pub.pem").exists()


# ============================================================================
# 7. Non-Project & Home Directory Failure Paths
# ============================================================================

def test_init_command_refuses_home_directory(monkeypatch, capsys):
    """init_command refuses to initialize at user home directory."""
    monkeypatch.setattr(Path, "cwd", lambda: Path.home())

    args = SimpleNamespace(template="solo", yes=True)
    res = init_command(args)
    assert res == 1
    err = capsys.readouterr().err
    assert "Error: Cannot initialise a Snodo project at your home directory." in err


def test_init_command_refuses_non_git_directory(tmp_path, monkeypatch, capsys):
    """init_command refuses to initialize when not in a git repository."""
    monkeypatch.chdir(tmp_path)

    args = SimpleNamespace(template="solo", yes=True)
    res = init_command(args)
    assert res == 1
    err = capsys.readouterr().err
    assert "Error: snodo requires a git repository. Run 'git init' first." in err
