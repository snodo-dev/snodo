import tomllib
from pathlib import Path


def test_package_metadata_matches_workspace_and_registers_intent_source() -> None:
    root = Path(__file__).resolve().parents[3]
    package = tomllib.loads(
        (root / "packages/snodo-source-github/pyproject.toml").read_text()
    )
    workspace = tomllib.loads((root / "pyproject.toml").read_text())

    assert package["project"]["version"] == workspace["project"]["version"]
    assert package["project"]["entry-points"]["snodo.intent_sources"]["github-issues"] == (
        "snodo_source_github.source:GithubIssuesSource"
    )
    assert any(dep.startswith("httpx") for dep in package["project"]["dependencies"])
