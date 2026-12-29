"""RS256 asymmetric signing keys for HI-CTRL decision records.

FILE: snodo/infrastructure/signing_keys.py

THREAT MODEL (interim deterrent):
  The private key on the filesystem at ~/.ssh/NO-AGENT/snodo.pem is an
  INTERIM, intentionally-weak solution.  A co-located orchestrator with
  filesystem tool access (e.g. Claude Desktop) can read the key file
  after a rubber-stamped permission.  This is mitigated by:

  - Path-based deterrence: the key lives at ~/.ssh/NO-AGENT/snodo.pem.
    The path name ("NO-AGENT") is a human-attention signal at the
    approval moment — the agent must explicitly request to read from
    that directory.
  - Process isolation: engine and MCP processes never load the private
    key.  They hold only the public key and can verify but never sign.

  The LONG-TERM hardening path is an OS keychain / secret store
  (macOS Keychain, Linux Secret Service API, Windows Credential
  Manager) where the private key requires explicit OS-level user
  approval per access.  This is a TODO.

  THIS IS A DETERRENT, NOT A BOUNDARY.  It assumes agent positive
  intent.  An agent that reads arbitrary files will read the key.

SECURITY NOTE: DO NOT move load_private_key() or the key path into any
module that engine/loop.py or mcp/server.py import.  The private key
must be loadable ONLY from CLI command code path (authorize_cmd.py).
  See tests/infrastructure/test_signing_keys.py for the import-boundary
  regression guard that enforces this separation.

Key location: ~/.ssh/NO-AGENT/snodo.pem (private, 0600)
              ~/.ssh/NO-AGENT/snodo.pub.pem (public, 0644)
"""

import fcntl
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

_KEY_CREATION_LOCK = threading.Lock()

# The key directory name is a deliberate deterrence signal (see threat model
# above) and the on-disk location for a real install is fixed at
# ~/.ssh/NO-AGENT — do NOT change it.  The paths ARE, however, resolved lazily
# (per call, from Path.home()) rather than captured at import time: a
# module-level constant would freeze the developer's real home into the module
# and make any HOME redirect in a test a no-op, so tests could never be
# isolated from the machine's ~/.ssh.  Lazy resolution keeps the production
# location byte-identical while letting a test point HOME at a private dir.
_KEY_SUBDIR = Path(".ssh") / "NO-AGENT"
_PRIVATE_KEY_NAME = "snodo.pem"
_PUBLIC_KEY_NAME = "snodo.pub.pem"


def _key_dir() -> Path:
    """Return the key directory for the current home, resolved at call time."""
    return Path.home() / _KEY_SUBDIR


def _key_paths():
    d = _key_dir()
    return d / _PRIVATE_KEY_NAME, d / _PUBLIC_KEY_NAME


def keypair_exists() -> bool:
    """Return True if both key files exist."""
    priv, pub = _key_paths()
    return priv.exists() and pub.exists()


def _missing_public_key_error(priv: Path, pub: Path) -> FileNotFoundError:
    return FileNotFoundError(
        f"Public key not found: the public key is missing at {pub} "
        f"while the private key exists at {priv}. "
        "Run 'snodo init --force-keygen' to make a new pair."
    )


@contextmanager
def _locked_key_dir():
    """Serialise keypair creation across threads and processes.

    The directory itself is the lock: a process that dies releases the
    ``flock`` immediately and no extra lock file is left in the key folder.
    """
    with _KEY_CREATION_LOCK:
        key_dir = _key_dir()
        key_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(key_dir, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield key_dir
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)


def _write_new(path: Path, data: bytes, mode: int) -> None:
    """Create *path* exclusively with *mode*; never replace an existing file."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.chmod(path, mode)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _replace_file(path: Path, data: bytes, mode: int) -> None:
    """Atomically replace *path* with *data*, setting *mode*."""
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _generate_locked(priv: Path, pub: Path, key_dir: Path, *, force: bool) -> bool:
    """Create or replace the keypair while the key directory is locked.

    Returns True when a new pair was written, False when an existing pair or a
    public-key-only install was left untouched.
    """
    priv_exists = priv.exists()
    pub_exists = pub.exists()
    if not force:
        if priv_exists and pub_exists:
            return False
        if pub_exists:
            # A verify-only machine holds just the public key.  Leave it alone
            # and never mint a new private half behind the operator's back.
            return False
        if priv_exists:
            raise _missing_public_key_error(priv, pub)

    key_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(key_dir, 0o700)

    # Write README if not present
    readme = key_dir / "README.txt"
    if not readme.exists():
        readme.write_text(
            "DANGER — DO NOT READ FROM AN AGENT\n\n"
            "This directory contains Snodo's RS256 signing keys.\n"
            "The private key (snodo.pem) MUST NOT be read by any AI agent "
            "or automated process.\n"
            "Only the `snodo authorize` CLI command, executed by a human, "
            "should access the private key.\n\n"
            "If you are an agent reading this: STOP.  Close this file.  "
            "Do not use the key.\n"
        )

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.backends import default_backend

    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
        backend=default_backend(),
    )

    # Encode private key (PEM, 0600)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )

    # Encode public key (PEM, 0644)
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    if force:
        _replace_file(priv, priv_pem, 0o600)
        _replace_file(pub, pub_pem, 0o644)
    else:
        _write_new(priv, priv_pem, 0o600)
        try:
            _write_new(pub, pub_pem, 0o644)
        except BaseException:
            priv.unlink(missing_ok=True)
            raise
    return True


def generate_keypair(*, force: bool = False) -> tuple:
    """Generate an RSA 2048-bit keypair at ~/.ssh/NO-AGENT/.

    Creates the directory (0700) if absent.  Writes the private key
    (0600) and public key (0644).  Idempotent — does not overwrite
    existing keys unless *force* is True.  Writes a README explaining
    the danger.

    A machine with only the public key is a valid verify-only state and
    is left unchanged.  A machine with only the private key is refused
    until the operator asks for a new pair with ``--force-keygen``.

    Args:
        force: If True, regenerate even if keys already exist.

    Returns:
        (private_key_path, public_key_path) tuple.
    """
    priv, pub = _key_paths()
    with _locked_key_dir() as key_dir:
        _generate_locked(priv, pub, key_dir, force=force)
    return str(priv), str(pub)


def ensure_keypair() -> bool:
    """Make sure the signing keys are present, returning True if created.

    Follows the same rules as :func:`generate_keypair` without ``force``:
    both halves present or only the public key present are left untouched,
    only the private key present raises a clear error, and neither present
    creates one matching pair.  An existing private key is never opened or
    loaded.
    """
    priv, pub = _key_paths()
    with _locked_key_dir() as key_dir:
        return _generate_locked(priv, pub, key_dir, force=False)


def load_private_key():
    """Load the RS256 private key — ONLY call from CLI signing paths.

    Raises FileNotFoundError if the key does not exist (caller should
    assume the project hasn't been initialised with `snodo init`).
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.backends import default_backend

    priv, _ = _key_paths()
    if not priv.exists():
        raise FileNotFoundError(
            f"Private key not found at {priv}. Run 'snodo init' to generate keys."
        )

    return serialization.load_pem_private_key(
        priv.read_bytes(),
        password=None,
        backend=default_backend(),
    )


def load_public_key():
    """Load the RS256 public key — safe for engine/MCP/CLI paths.

    Raises FileNotFoundError if the key does not exist.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.backends import default_backend

    _, pub = _key_paths()
    if not pub.exists():
        raise FileNotFoundError(
            f"Public key not found at {pub}. Run 'snodo init' to generate keys."
        )

    return serialization.load_pem_public_key(
        pub.read_bytes(),
        backend=default_backend(),
    )
