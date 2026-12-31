"""Web addresses and action references in a task spec are not file paths.

FILE: tests/infrastructure/test_web_address_in_a_spec.py
"""

from pathlib import Path

from snodo.infrastructure.worktree import (
    _spec_referenced_paths,
    check_spec_paths_exist,
)


def test_web_addresses_are_not_repository_paths(tmp_path: Path):
    spec = "\n".join(
        [
            "Fetch https://example.test/data/config.json for the schema.",
            "Fetch `https://example.test/data/config.json` for the schema.",
            "See [the schema](https://example.test/data/config.json) for details.",
            "Call http://localhost:3000/api/v1/items.json to check.",
            "Open https://example.test/search?q=docs/guide/intro.md for info.",
        ]
    )

    assert _spec_referenced_paths(spec, str(tmp_path)) == []
    assert check_spec_paths_exist(str(tmp_path), spec) == []


def test_github_action_reference_is_not_a_repository_path(tmp_path: Path):
    spec = (
        "Uses actions/checkout@v4 and `actions/setup-python@v5.1.0` in the workflow.\n"
        "Also pinned to owner/name@1.2.3."
    )

    assert _spec_referenced_paths(spec, str(tmp_path)) == []
    assert check_spec_paths_exist(str(tmp_path), spec) == []


def test_file_next_to_a_web_address_is_still_found(tmp_path: Path):
    spec = "Read https://example.test/spec.json and docs/local.md together."

    assert _spec_referenced_paths(spec, str(tmp_path)) == ["docs/local.md"]
    assert check_spec_paths_exist(str(tmp_path), spec) == ["docs/local.md"]


def test_missing_file_that_is_not_an_address_is_still_an_error(tmp_path: Path):
    spec = "Follow docs/missing/guide.md for the requirements."

    assert _spec_referenced_paths(spec, str(tmp_path)) == ["docs/missing/guide.md"]
    assert check_spec_paths_exist(str(tmp_path), spec) == ["docs/missing/guide.md"]


def test_file_below_folder_with_at_sign_is_still_found(tmp_path: Path):
    target = tmp_path / "packages" / "@acme" / "widget" / "index.ts"
    target.parent.mkdir(parents=True)
    target.write_text("export {}\n")

    spec = "Update packages/@acme/widget/index.ts and src/user@example.com."

    assert _spec_referenced_paths(spec, str(tmp_path)) == [
        "packages/@acme/widget/index.ts",
        "src/user@example.com",
    ]
    assert check_spec_paths_exist(str(tmp_path), spec) == ["src/user@example.com"]
