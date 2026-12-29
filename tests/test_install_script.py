from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from snodo.cli.banner import plain_wordmark


INSTALLER = Path(__file__).parents[1] / "docs" / "install.sh"
WORDMARK = (
    "╭──  ┌─╮  ╭─╮  ╭─┤  ╭─╮   ╭─┤  ╭─╮  ╷   ╷\n"
    "╰─╮  │ │  │ │  │ │  │ │   │ │  ├─╯  ╰╮ ╭╯\n"
    "──╯  ╵ ╵  ╰─╯  ╰─╯  ╰─╯ ▪ ╰─╯  ╰──   ╰─╯"
)

SOURCES = {
    "released": "snodo v{version}\n- snodo ({bin_dir}/snodo)\n",
    "git": (
        "snodo v{version} [required:  git+https://github.com/snodo-dev/snodo]\n"
        "- snodo ({bin_dir}/snodo)\n"
    ),
    "folder": (
        "snodo v{version} [required: file:///home/person/dev/snodo]\n"
        "- snodo ({bin_dir}/snodo)\n"
    ),
}


def test_installer_wordmark_matches_cli() -> None:
    source = INSTALLER.read_text()
    match = re.search(r"<<'WORDMARK'\n(.*?)\nWORDMARK", source, re.DOTALL)
    assert match is not None, "installer plain wordmark block was not found"
    installer_rows = match.group(1).splitlines()
    cli_rows = plain_wordmark().splitlines()[:3]
    cli_rows[2] = re.sub(r"  \S+$", "", cli_rows[2])
    assert installer_rows == cli_rows


def _write_snodo(path: Path, version: str) -> None:
    path.write_text(f"#!/bin/sh\necho 'snodo {version}'\n")
    path.chmod(0o755)


def run_installer(
    tmp_path: Path,
    *,
    present: bool,
    source: str = "released",
    version: str = "1.0.0",
    new_version: str = "2.0.0",
    fail: bool = False,
) -> tuple[subprocess.CompletedProcess[str], str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    listing = SOURCES[source].format(version=version, bin_dir=bin_dir)
    fail_code = 1 if fail else 0
    uv_script = f"""#!/bin/sh
printf '%s\\n' "$*" >> '{calls}'
if [ "$1 $2" = "tool list" ]; then
    printf '%s' '{listing}'
    exit 0
fi
if [ "$1 $2 $3" = 'tool install snodo' ] || [ "$1 $2 $3" = 'tool upgrade snodo' ] || [ "$1 $2 $3 $4" = 'tool install --force snodo' ]; then
    if [ {fail_code} -eq 1 ]; then
        printf '%s\\n' 'uv: simulated installation failure' >&2
        exit 1
    fi
    cat > '{bin_dir}/snodo' <<'SNODO'
#!/bin/sh
echo 'snodo {new_version}'
SNODO
    chmod +x '{bin_dir}/snodo'
fi
if [ "$1" = --version ]; then echo 'uv 0.9.0'; fi
"""
    (bin_dir / "uv").write_text(uv_script)
    (bin_dir / "uv").chmod(0o755)
    if present:
        _write_snodo(bin_dir / "snodo", version)
    env = os.environ.copy()
    env.update(PATH=f"{bin_dir}:/usr/bin:/bin", HOME=str(tmp_path), NO_COLOR="")
    env.pop("NO_COLOR")
    result = subprocess.run(
        ["sh", str(INSTALLER)], capture_output=True, text=True, env=env, check=False
    )
    return result, calls.read_text()


def test_installs_when_snodo_is_missing(tmp_path: Path) -> None:
    result, calls = run_installer(tmp_path, present=False)
    assert result.returncode == 0
    assert calls.splitlines() == ["--version", "tool install snodo"]
    assert "Installed snodo 2.0.0" in result.stdout


def test_upgrades_existing_snodo(tmp_path: Path) -> None:
    result, calls = run_installer(tmp_path, present=True)
    assert result.returncode == 0
    assert calls.splitlines() == [
        "--version",
        "tool list --show-version-specifiers",
        "tool upgrade snodo",
    ]
    assert "Updated snodo 1.0.0 → snodo 2.0.0" in result.stdout


def test_upgrades_when_pypi_version_is_already_newest(tmp_path: Path) -> None:
    result, calls = run_installer(
        tmp_path, present=True, version="2.0.0", new_version="2.0.0"
    )
    assert result.returncode == 0
    assert calls.splitlines() == [
        "--version",
        "tool list --show-version-specifiers",
        "tool upgrade snodo",
    ]
    assert "Updated" not in result.stdout
    assert "snodo 2.0.0 is the newest version already." in result.stdout


@pytest.mark.parametrize(
    ("source", "origin"),
    [("git", "a git address"), ("folder", "a folder")],
)
def test_replaces_snodo_from_another_source(
    tmp_path: Path, source: str, origin: str
) -> None:
    result, calls = run_installer(tmp_path, present=True, source=source)
    assert result.returncode == 0
    assert calls.splitlines() == [
        "--version",
        "tool list --show-version-specifiers",
        "tool install --force snodo",
    ]
    assert (
        f"snodo 1.0.0 from {origin} is replaced by the released version from PyPI."
        in result.stdout
    )
    assert "Updated snodo 1.0.0 → snodo 2.0.0" in result.stdout


def test_replaces_other_source_even_when_version_is_already_newest(
    tmp_path: Path,
) -> None:
    result, _ = run_installer(
        tmp_path, present=True, source="git", version="2.0.0", new_version="2.0.0"
    )
    assert result.returncode == 0
    assert (
        "snodo 2.0.0 from a git address is replaced by the released version from PyPI."
        in result.stdout
    )
    assert "snodo 2.0.0 is the newest version already." in result.stdout
    assert "Updated" not in result.stdout


@pytest.mark.parametrize(
    ("present", "source", "error"),
    [
        (False, "released", "Could not install snodo."),
        (True, "released", "Could not update snodo."),
        (True, "git", "Could not install the released version of snodo."),
    ],
)
def test_failed_installation_ends_with_an_error(
    tmp_path: Path, present: bool, source: str, error: str
) -> None:
    result, _ = run_installer(
        tmp_path, present=present, source=source, fail=True
    )
    assert result.returncode != 0
    assert error in result.stderr
    assert "Installed" not in result.stdout
    assert "Updated" not in result.stdout
    assert "is replaced" not in result.stdout


def test_piped_output_is_plain_and_includes_wordmark(tmp_path: Path) -> None:
    result, _ = run_installer(tmp_path, present=False)
    assert result.returncode == 0
    assert "\x1b" not in result.stdout
    assert WORDMARK in result.stdout
