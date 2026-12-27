import tomllib
from pathlib import Path


def test_package_metadata_matches_workspace_and_registers_tracker() -> None:
    root = Path(__file__).resolve().parents[3]
    package = tomllib.loads(
        (root / "packages/snodo-tracker-linear/pyproject.toml").read_text()
    )
    workspace = tomllib.loads((root / "pyproject.toml").read_text())

    assert package["project"]["version"] == workspace["project"]["version"]
    assert package["project"]["entry-points"]["snodo.trackers"]["linear"] == (
        "snodo_tracker_linear.tracker:LinearTracker"
    )
    assert any(dep.startswith("httpx") for dep in package["project"]["dependencies"])
