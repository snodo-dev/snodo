"""Run the @snodo/dispatch-core TypeScript tests inside the pytest run."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import tomllib

ROOT = Path(__file__).resolve().parents[2]
PACKAGE_DIR = ROOT / "packages" / "snodo-dispatch-core"
NODE_MIN_VERSION = (22, 18)
NODE_MIN_LABEL = "22.18"


def parse_node_version(output: str) -> tuple[int, ...]:
    """Parse `node --version` output into a tuple of integers."""
    match = re.search(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?", output.strip())
    if match is None:
        raise ValueError(f"unrecognized node version output: {output!r}")
    return tuple(int(part) for part in match.groups() if part is not None)


def skip_reason(node_path: str | None, version_output: str | None) -> str | None:
    """Return why the node tests must be skipped, or None when they can run."""
    if node_path is None:
        return (
            "node is not on PATH; Node.js "
            f"{NODE_MIN_LABEL} or newer is required to run dispatch-core tests"
        )
    if version_output is None:
        return (
            "could not determine the node version; Node.js "
            f"{NODE_MIN_LABEL} or newer is required to run dispatch-core tests"
        )
    version = parse_node_version(version_output)
    if version < NODE_MIN_VERSION:
        return (
            f"node {version_output.strip()} is older than {NODE_MIN_LABEL}; "
            "Node.js 22.18 or newer is required to strip TypeScript types by default"
        )
    return None


def _node_skip_reason() -> str | None:
    node_path = shutil.which("node")
    if node_path is None:
        return skip_reason(None, None)
    completed = subprocess.run(
        [node_path, "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return skip_reason(node_path, None)
    return skip_reason(node_path, completed.stdout)


def _dispatch_test_files() -> list[Path]:
    test_dir = PACKAGE_DIR / "test"
    if not test_dir.is_dir():
        return []
    return sorted(test_dir.glob("*.test.ts"))


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "dispatch_test_file" in metafunc.fixturenames:
        files = _dispatch_test_files()
        metafunc.parametrize(
            "dispatch_test_file",
            files,
            ids=[path.name for path in files],
        )


def test_package_metadata() -> None:
    package_json = json.loads((PACKAGE_DIR / "package.json").read_text(encoding="utf-8"))
    assert package_json["name"] == "@snodo/dispatch-core"
    assert package_json["private"] is True
    assert package_json["type"] == "module"
    assert "dependencies" not in package_json

    entry = PACKAGE_DIR / "src" / "index.ts"
    assert entry.is_file(), f"entry file missing: {entry}"

    def resolves_to_entry(target: object) -> bool:
        if isinstance(target, str):
            return (PACKAGE_DIR / target).resolve() == entry.resolve()
        if isinstance(target, dict):
            if all(resolves_to_entry(value) for value in target.values()):
                return bool(target)
            if "." in target:
                return resolves_to_entry(target["."])
        return False

    assert resolves_to_entry(package_json["main"])
    assert resolves_to_entry(package_json["types"])
    assert resolves_to_entry(package_json["exports"])


def test_architecture_row() -> None:
    architecture = (ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
    rows = []
    for line in architecture.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and cells[0] == "**snodo-dispatch-core**":
            rows.append(cells)
    assert len(rows) == 1
    assert rows[0][2] == "`packages/snodo-dispatch-core/src/index.ts`"


def test_workspace_excludes_package() -> None:
    with (ROOT / "pyproject.toml").open("rb") as source:
        project = tomllib.load(source)
    exclude = project["tool"]["uv"]["workspace"]["exclude"]
    assert "packages/snodo-dispatch-core" in exclude


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("v22.18.0\n", (22, 18, 0)),
        ("22.18.1", (22, 18, 1)),
        ("v20.0.0", (20, 0, 0)),
        ("24.1.12", (24, 1, 12)),
    ],
)
def test_parse_node_version(output: str, expected: tuple[int, ...]) -> None:
    assert parse_node_version(output) == expected


def test_skip_reason_when_node_missing_or_old() -> None:
    missing = skip_reason(None, None)
    assert missing is not None
    assert "not on PATH" in missing
    assert NODE_MIN_LABEL in missing

    old = skip_reason("/usr/bin/node", "v20.0.0")
    assert old is not None
    assert "older than" in old
    assert NODE_MIN_LABEL in old

    assert skip_reason("/usr/bin/node", "v22.18.0") is None


def test_skip_reason_reports_unreadable_version() -> None:
    reason = skip_reason("/usr/bin/node", None)
    assert reason is not None
    assert NODE_MIN_LABEL in reason


def test_dispatch_core_ts_file(dispatch_test_file: Path) -> None:
    reason = _node_skip_reason()
    if reason is not None:
        pytest.skip(reason)
    relative = dispatch_test_file.relative_to(PACKAGE_DIR)
    completed = subprocess.run(
        ["node", "--test", str(relative)],
        cwd=PACKAGE_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, (
        f"node --test {relative} failed with exit {completed.returncode}\n"
        f"{completed.stdout}\n{completed.stderr}"
    )
