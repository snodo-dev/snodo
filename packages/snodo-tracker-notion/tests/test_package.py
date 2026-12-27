import tomllib
from pathlib import Path


def test_package_metadata_matches_workspace_and_registers_tracker() -> None:
    root = Path(__file__).resolve().parents[3]
    package = tomllib.loads(
        (root / "packages/snodo-tracker-notion/pyproject.toml").read_text()
    )
    workspace = tomllib.loads((root / "pyproject.toml").read_text())

    assert package["project"]["version"] == workspace["project"]["version"]
    assert package["project"]["entry-points"]["snodo.trackers"]["notion"] == (
        "snodo_tracker_notion.tracker:NotionTracker"
    )
    assert any(dep.startswith("httpx") for dep in package["project"]["dependencies"])
