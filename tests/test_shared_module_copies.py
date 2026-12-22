"""A module path that two installed packages both provide must hold identical code."""

from pathlib import Path


ROOT = Path(__file__).parents[1]


def test_modules_provided_by_two_packages_are_identical() -> None:
    top = ROOT / "snodo"
    for package in sorted((ROOT / "packages").glob("*/src/snodo")):
        for path in package.rglob("*.py"):
            twin = top / path.relative_to(package)
            if twin.exists():
                assert twin.read_text(encoding="utf-8") == path.read_text(encoding="utf-8"), (
                    f"{twin.relative_to(ROOT)} and {path.relative_to(ROOT)} differ; "
                    "the last package installed would win"
                )
