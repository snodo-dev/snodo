"""Regression guard for the RS256 signing-key boundary.

FILE: tests/infrastructure/test_signing_keys.py

W5-05a's security claim: engine and MCP processes cannot reach the
private key, therefore cannot mint DecisionRecords.  This test
proves the boundary structurally, and must FAIL if anyone adds a
private-key import to any engine or MCP module.

The import-graph test walks the engine/ and mcp/ module trees
(via ast) and asserts none of the forbidden symbols appear.
"""

import ast
from pathlib import Path

import pytest

# Forbidden symbols — any of these in an engine/MCP module breaks the boundary.
_FORBIDDEN = {
    "load_private_key",
    "signing_issuer",       # factory that calls load_private_key
    "SigningDecisionRecordIssuer",
}
# Paths that MUST be able to reach the private key (positive control).
_PRIVILEGED_PATHS = {
    "snodo/cli/commands/authorize_cmd.py",
}

# Engine and MCP module roots — all .py files under these dirs are checked.
_ENGINE_ROOT = Path(__file__).parent.parent.parent / "snodo" / "engine"
_MCP_ROOT = Path(__file__).parent.parent.parent / "snodo" / "mcp"
_PROJECT_ROOT = Path(__file__).parent.parent.parent


# ------------------------------------------------------------------#
# Import-graph boundary guard
# ------------------------------------------------------------------#

def _collect_imports(file_path: Path) -> set:
    """AST-parse *file_path* and return the set of names it imports."""
    try:
        tree = ast.parse(file_path.read_text())
    except (SyntaxError, UnicodeDecodeError):
        return set()

    names: set = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name.split(".")[0])
                names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.add(node.module.split(".")[0])
            for alias in node.names:
                names.add(alias.asname or alias.name)
    return names


def _find_violations(root: Path) -> list:
    """Walk *root* recursively and collect (file, symbol) violations."""
    violations = []
    for py_file in sorted(root.rglob("*.py")):
        if py_file.name == "__init__.py" and py_file.parent == root:
            continue  # skip package-init, check the real modules
        imports = _collect_imports(py_file)
        for forbidden in _FORBIDDEN:
            if forbidden in imports:
                rel = py_file.relative_to(_PROJECT_ROOT)
                violations.append((str(rel), forbidden))
    return violations


def test_engine_modules_never_import_private_key():
    """No engine module imports load_private_key, signing_issuer, or SigningDecisionRecordIssuer."""
    violations = _find_violations(_ENGINE_ROOT)
    assert violations == [], (
        "ENGINE MODULES REACH THE PRIVATE KEY:\n"
        + "\n".join(f"  {f}: imports {s}" for f, s in violations)
        + "\n\nThis breaks the W5-05a security boundary. "
        "The engine must NEVER import the private key. "
        "Use verify_only_issuer() / VerifyOnlyDecisionRecordIssuer instead."
    )


def test_mcp_modules_never_import_private_key():
    """No MCP module imports load_private_key, signing_issuer, or SigningDecisionRecordIssuer."""
    violations = _find_violations(_MCP_ROOT)
    assert violations == [], (
        "MCP MODULES REACH THE PRIVATE KEY:\n"
        + "\n".join(f"  {f}: imports {s}" for f, s in violations)
        + "\n\nThis breaks the W5-05a security boundary. "
        "The MCP server must NEVER import the private key. "
        "Use verify_only_issuer() / VerifyOnlyDecisionRecordIssuer instead."
    )


# ------------------------------------------------------------------#
# Positive control — CLI must reach the private key
# ------------------------------------------------------------------#

def test_privileged_path_reaches_private_key():
    """The authorize CLI command CAN import the signing issuer — it must."""
    missing = []
    for rel_path in _PRIVILEGED_PATHS:
        full = _PROJECT_ROOT / rel_path
        if not full.exists():
            missing.append(rel_path)
            continue
        imports = _collect_imports(full)
        # The privileged path reaches it via signing_issuer, not necessarily
        # by importing load_private_key directly.  Check that at least the
        # SigningDecisionRecordIssuer or signing_issuer is reachable.
        if not (imports & {"signing_issuer", "SigningDecisionRecordIssuer"}):
            missing.append(f"{rel_path} (does not import signing_issuer or SigningDecisionRecordIssuer)")
    assert missing == [], (
        "PRIVILEGED PATHS CANNOT REACH THE PRIVATE KEY:\n"
        + "\n".join(f"  {m}" for m in missing)
        + "\n\nThe legitimate CLI path must be able to sign. "
        "If this fails, authorize_cmd.py can no longer mint DecisionRecords."
    )


# ------------------------------------------------------------------#
# Behavioral guard — VerifyOnly cannot mint
# ------------------------------------------------------------------#

def test_verify_only_issuer_raises_on_mint():
    """VerifyOnlyDecisionRecordIssuer raises DecisionMintRejectedError on mint."""
    from cryptography.hazmat.backends import default_backend

    # Generate throwaway keypair for test
    from cryptography.hazmat.primitives.asymmetric import rsa
    from snodo.core.interfaces import ValidatorResult
    from snodo.infrastructure.decisions import (
        DecisionMintRejectedError,
        VerifyOnlyDecisionRecordIssuer,
    )
    private = rsa.generate_private_key(65537, 2048, backend=default_backend())
    public = private.public_key()

    issuer = VerifyOnlyDecisionRecordIssuer(public)
    result = ValidatorResult(validator_id="test", severity="warn", justification="test")

    with pytest.raises(DecisionMintRejectedError, match="cannot mint"):
        issuer.issue_record(
            task_ref="t1", validator_id="v1",
            validator_result=result, decision="proceed",
            justification="test",
        )


def test_verify_only_issuer_can_verify():
    """VerifyOnlyDecisionRecordIssuer can verify records signed by a signing issuer."""
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.asymmetric import rsa
    from snodo.core.interfaces import ValidatorResult
    from snodo.infrastructure.decisions import (
        SigningDecisionRecordIssuer,
        VerifyOnlyDecisionRecordIssuer,
    )
    private = rsa.generate_private_key(65537, 2048, backend=default_backend())
    public = private.public_key()

    signer = SigningDecisionRecordIssuer(private)
    verifier = VerifyOnlyDecisionRecordIssuer(public)

    result = ValidatorResult(validator_id="v1", severity="warn", justification="concern")
    record = signer.issue_record("t1", "v1", result, "proceed", "human override")

    payload = verifier.verify_record(record.jwt, expected_task_ref="t1")
    assert payload is not None
    assert payload["decision"] == "proceed"


def test_tampered_rs256_record_fails():
    """RS256 signature tampering is detected."""
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.asymmetric import rsa
    from snodo.core.interfaces import ValidatorResult
    from snodo.infrastructure.decisions import (
        SigningDecisionRecordIssuer,
        VerifyOnlyDecisionRecordIssuer,
    )
    private = rsa.generate_private_key(65537, 2048, backend=default_backend())
    public = private.public_key()

    signer = SigningDecisionRecordIssuer(private)
    verifier = VerifyOnlyDecisionRecordIssuer(public)

    result = ValidatorResult(validator_id="v1", severity="warn", justification="concern")
    record = signer.issue_record("t1", "v1", result, "proceed", "human override")

    # Tamper: flip one byte in the base64-encoded payload
    parts = record.jwt.split(".")
    tampered = f"{parts[0]}.{parts[1] + 'X'}.{parts[2]}"
    assert verifier.verify_record(tampered) is None


def test_keypair_generation_idempotent(isolate_home):
    """generate_keypair is idempotent — second call is a no-op.

    The keys must land under the session-isolated HOME (conftest
    isolate_home), never the machine's real ~/.ssh.
    """
    from snodo.infrastructure.signing_keys import generate_keypair, keypair_exists

    priv, pub = generate_keypair()
    assert keypair_exists()
    assert Path(priv).is_relative_to(isolate_home)
    assert Path(pub).is_relative_to(isolate_home)

    # Second call should not overwrite
    priv2, pub2 = generate_keypair()
    assert priv2 == priv
    assert pub2 == pub
    assert keypair_exists()


def test_signing_issuer_raises_on_blocker():
    """Minting for blocker severity raises DecisionInvalidSeverityError."""
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.asymmetric import rsa
    from snodo.core.interfaces import ValidatorResult
    from snodo.infrastructure.decisions import (
        DecisionInvalidSeverityError,
        SigningDecisionRecordIssuer,
    )
    private = rsa.generate_private_key(65537, 2048, backend=default_backend())

    issuer = SigningDecisionRecordIssuer(private)
    result = ValidatorResult(validator_id="v1", severity="blocker", justification="critical")

    with pytest.raises(DecisionInvalidSeverityError, match="blocker"):
        issuer.issue_record("t1", "v1", result, "proceed", "override")


def test_hs256_legacy_record_returned_none():
    """An HS256-signed DecisionRecord fails verification (retired scheme)."""
    import jwt
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives.asymmetric import rsa
    from snodo.infrastructure.decisions import VerifyOnlyDecisionRecordIssuer
    private = rsa.generate_private_key(65537, 2048, backend=default_backend())

    # Sign with HS256 (old scheme)
    secret = "test-secret-at-least-32-bytes-long!!"
    payload = {
        "iat": "2025-01-01T00:00:00Z",
        "task_ref": "t1",
        "validator_id": "v1",
        "adjudicated_severity": "warn",
        "adjudicated_justification": "concern",
        "decision": "proceed",
        "justification": "ok",
        "resolved_by": "human",
    }
    hs256_jwt = jwt.encode(payload, secret, algorithm="HS256")

    verifier = VerifyOnlyDecisionRecordIssuer(private.public_key())
    assert verifier.verify_record(hs256_jwt) is None


# ------------------------------------------------------------------#
# Signing key creation rules
# ------------------------------------------------------------------#

@pytest.fixture
def clean_key_home(isolate_home, tmp_path, monkeypatch):
    """Point HOME at an empty subdirectory of the isolated fake home."""
    home = isolate_home / "signing-key-cases" / tmp_path.name
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def _new_key_pems():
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


def _assert_pair_matches(priv_path: Path, pub_path: Path):
    from cryptography.hazmat.primitives import serialization

    private = serialization.load_pem_private_key(priv_path.read_bytes(), password=None)
    public = serialization.load_pem_public_key(pub_path.read_bytes())
    assert private.public_key().public_numbers() == public.public_numbers()


def test_public_only_is_left_untouched(clean_key_home):
    """A verify-only machine keeps its public key and gets no private key."""
    from snodo.infrastructure.signing_keys import (
        ensure_keypair,
        generate_keypair,
        keypair_exists,
    )

    key_dir = clean_key_home / ".ssh" / "NO-AGENT"
    key_dir.mkdir(parents=True)
    _, pub_pem = _new_key_pems()
    pub_path = key_dir / "snodo.pub.pem"
    priv_path = key_dir / "snodo.pem"
    pub_path.write_bytes(pub_pem)

    generate_keypair()

    assert pub_path.read_bytes() == pub_pem
    assert not priv_path.exists()
    assert not keypair_exists()
    assert [p.name for p in key_dir.iterdir()] == ["snodo.pub.pem"]

    assert ensure_keypair() is False
    assert pub_path.read_bytes() == pub_pem
    assert not priv_path.exists()
    assert [p.name for p in key_dir.iterdir()] == ["snodo.pub.pem"]


def test_private_only_raises_without_writing(clean_key_home):
    """A missing public half is refused with force-keygen guidance."""
    from snodo.infrastructure.signing_keys import ensure_keypair, generate_keypair

    key_dir = clean_key_home / ".ssh" / "NO-AGENT"
    key_dir.mkdir(parents=True)
    priv_pem, _ = _new_key_pems()
    priv_path = key_dir / "snodo.pem"
    pub_path = key_dir / "snodo.pub.pem"
    priv_path.write_bytes(priv_pem)

    with pytest.raises(FileNotFoundError) as excinfo:
        generate_keypair()

    message = str(excinfo.value)
    assert "public key is missing" in message.lower()
    assert "snodo init --force-keygen" in message
    assert "new pair" in message
    assert priv_path.read_bytes() == priv_pem
    assert not pub_path.exists()
    assert [p.name for p in key_dir.iterdir()] == ["snodo.pem"]

    with pytest.raises(FileNotFoundError, match="snodo init --force-keygen"):
        ensure_keypair()

    assert priv_path.read_bytes() == priv_pem
    assert not pub_path.exists()
    assert [p.name for p in key_dir.iterdir()] == ["snodo.pem"]


def test_neither_present_creates_matching_pair_with_permissions(clean_key_home):
    """A fresh machine gets both keys with the documented modes and README."""
    import stat

    from snodo.infrastructure.signing_keys import generate_keypair, keypair_exists

    priv, pub = generate_keypair()
    priv_path, pub_path = Path(priv), Path(pub)
    key_dir = clean_key_home / ".ssh" / "NO-AGENT"

    assert priv_path == key_dir / "snodo.pem"
    assert pub_path == key_dir / "snodo.pub.pem"
    assert keypair_exists()
    assert stat.S_IMODE(key_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(priv_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(pub_path.stat().st_mode) == 0o644
    assert (key_dir / "README.txt").is_file()
    assert "DANGER" in (key_dir / "README.txt").read_text()
    _assert_pair_matches(priv_path, pub_path)


def test_force_replaces_both_keys_with_a_new_matching_pair(clean_key_home):
    """force=True still regenerates both halves."""
    from snodo.infrastructure.signing_keys import generate_keypair

    priv, pub = generate_keypair()
    priv_path, pub_path = Path(priv), Path(pub)
    old_priv = priv_path.read_bytes()
    old_pub = pub_path.read_bytes()

    generate_keypair(force=True)

    assert priv_path.read_bytes() != old_priv
    assert pub_path.read_bytes() != old_pub
    _assert_pair_matches(priv_path, pub_path)


def test_ensure_keypair_reports_creation_and_never_loads_existing_private(
    clean_key_home,
):
    """ensure_keypair returns True once, then False without reading the key."""
    from snodo.infrastructure.signing_keys import ensure_keypair, keypair_exists

    assert ensure_keypair() is True
    assert keypair_exists()
    priv_path = clean_key_home / ".ssh" / "NO-AGENT" / "snodo.pem"
    pub_path = clean_key_home / ".ssh" / "NO-AGENT" / "snodo.pub.pem"
    _assert_pair_matches(priv_path, pub_path)

    assert ensure_keypair() is False

    # Corrupt content proves the helper checks existence only and never
    # parses or loads an existing private key.
    priv_path.write_bytes(b"not a private key")
    pub_path.write_bytes(b"not a public key")
    assert ensure_keypair() is False
    assert priv_path.read_bytes() == b"not a private key"
    assert pub_path.read_bytes() == b"not a public key"


@pytest.mark.parametrize("entrypoint", ["generate_keypair", "ensure_keypair"])
def test_concurrent_first_calls_leave_one_matching_pair(clean_key_home, entrypoint):
    """Several simultaneous first calls all succeed against one pair."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import snodo.infrastructure.signing_keys as signing_keys

    entry = getattr(signing_keys, entrypoint)
    workers = 6
    barrier = threading.Barrier(workers)

    def call():
        barrier.wait()
        return entry()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda _: call(), range(workers)))

    if entrypoint == "ensure_keypair":
        assert results.count(True) == 1
        assert results.count(False) == workers - 1

    key_dir = clean_key_home / ".ssh" / "NO-AGENT"
    priv_path = key_dir / "snodo.pem"
    pub_path = key_dir / "snodo.pub.pem"
    assert priv_path.is_file()
    assert pub_path.is_file()
    _assert_pair_matches(priv_path, pub_path)
    assert sorted(p.name for p in key_dir.iterdir()) == [
        "README.txt",
        "snodo.pem",
        "snodo.pub.pem",
    ]
