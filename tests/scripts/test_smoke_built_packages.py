"""Tests for scripts/smoke_built_packages.sh."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "smoke_built_packages.sh"

PACKAGES = (
    "snodo",
    "snodo-core",
    "snodo-engine",
    "snodo-foundation",
    "snodo-mcp",
    "snodo-provider-github",
    "snodo-provider-gitlab",
    "snodo-source-github",
    "snodo-tools",
    "snodo-tracker-jira",
    "snodo-tracker-linear",
    "snodo-tracker-notion",
    "snodo-validator-tool-jev",
)


def _wheel_name(package: str, version: str) -> str:
    return f"{package.replace('-', '_')}-{version}-py3-none-any.whl"


def _write_dist(
    dist: Path,
    version: str = "1.2.3",
    *,
    omit: str | None = None,
    override: dict[str, str] | None = None,
) -> None:
    dist.mkdir(parents=True, exist_ok=True)
    versions = override or {}
    for package in PACKAGES:
        if package == omit:
            continue
        package_version = versions.get(package, version)
        (dist / _wheel_name(package, package_version)).write_text("wheel", encoding="utf-8")
        normalized = package.replace("-", "_")
        (dist / f"{normalized}-{package_version}.tar.gz").write_text("sdist", encoding="utf-8")


def _run(dist: Path, version: str):
    return subprocess.run(
        [
            "bash",
            str(SCRIPT),
            "--dist",
            str(dist),
            "--version",
            version,
            "--check-only",
        ],
        capture_output=True,
        text=True,
        check=False,
    )


def test_check_only_passes_when_every_package_is_in_dist_at_the_version(tmp_path):
    dist = tmp_path / "dist"
    _write_dist(dist, "1.2.3")

    result = _run(dist, "v1.2.3")

    assert result.returncode == 0, result.stderr
    assert "Verified 13 built packages" in result.stdout


def test_fails_when_a_package_is_missing_from_dist(tmp_path):
    dist = tmp_path / "dist"
    _write_dist(dist, "1.2.3", omit="snodo-engine")

    result = _run(dist, "1.2.3")

    assert result.returncode != 0
    assert "snodo-engine" in result.stderr
    assert "missing" in result.stderr.lower()


def test_fails_when_a_built_package_has_a_different_version(tmp_path):
    dist = tmp_path / "dist"
    _write_dist(dist, "1.2.3", override={"snodo-tools": "1.2.4"})

    result = _run(dist, "1.2.3")

    assert result.returncode != 0
    assert "snodo-tools" in result.stderr
    assert "version mismatch" in result.stderr.lower()
    assert "1.2.4" in result.stderr
    assert "1.2.3" in result.stderr


def test_fails_when_only_the_expected_version_is_missing_from_a_mixed_dist(tmp_path):
    dist = tmp_path / "dist"
    _write_dist(dist, "1.2.3", omit="snodo-core")
    (dist / _wheel_name("snodo-core", "1.2.2")).write_text("wheel", encoding="utf-8")

    result = _run(dist, "1.2.3")

    assert result.returncode != 0
    assert "snodo-core" in result.stderr
    assert "1.2.2" in result.stderr
