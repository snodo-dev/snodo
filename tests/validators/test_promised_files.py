"""Missing files a ticket promises to create are found without a model.

FILE: tests/validators/test_promised_files.py
"""

import pytest

from snodo.validators.promised_files import missing_promised_files


CASES = [
    # The forms in which a ticket marks a file as new.
    (
        "new-file-create-it",
        "Files that may change: tests/new_a.py (new file, create it), src/a.py",
        (),
        ["tests/new_a.py"],
    ),
    (
        "new-file-marker",
        "Files that may change: docs/new.md (new file), src/b.py (new file)",
        (),
        ["docs/new.md", "src/b.py"],
    ),
    (
        "new-file-marker-heading",
        "### scripts/new_tool.py (new file)",
        (),
        ["scripts/new_tool.py"],
    ),
    (
        "create-path-line",
        "Create scripts/new_tool.py",
        (),
        ["scripts/new_tool.py"],
    ),
    (
        "create-path-list-item",
        "- Create tests/new_b.py\n* Create tests/new_c.py\n1. Create tests/new_d.py",
        (),
        ["tests/new_b.py", "tests/new_c.py", "tests/new_d.py"],
    ),
    (
        "create-path-trailing-period",
        "Create docs/new_guide.md.",
        (),
        ["docs/new_guide.md"],
    ),
    (
        "create-the-new-file-line",
        "create the new file src/new_e.py",
        (),
        ["src/new_e.py"],
    ),
    (
        "create-the-new-file-list-item",
        "- create the new file tests/new_f.py",
        (),
        ["tests/new_f.py"],
    ),
    (
        "existing-promised-file-is-not-missing",
        "Files that may change: tests/existing.py (new file, create it)",
        ("tests/existing.py",),
        [],
    ),
    (
        "other-existing-path-is-not-retrospective",
        "Files that may change: src/existing.py, tests/new_g.py (new file)",
        (),
        ["tests/new_g.py"],
    ),
    # A path in an example never counts.
    (
        "example-sentence",
        "For example, tests/example.py (new file) shows the layout.",
        (),
        [],
    ),
    (
        "example-label",
        "Example: tests/example.py (new file)",
        (),
        [],
    ),
    (
        "example-block",
        "For example:\nCreate tests/example.py",
        (),
        [],
    ),
    (
        "for-instance-block",
        "For instance:\nCreate tests/example.py",
        (),
        [],
    ),
    # A path in quoted text never counts.
    (
        "quoted-path",
        '"tests/quoted.py" (new file)',
        (),
        [],
    ),
    (
        "quoted-sentence",
        '"See tests/quoted.py (new file) for details"',
        (),
        [],
    ),
    (
        "quoted-single",
        "'Create tests/quoted.py'",
        (),
        [],
    ),
    (
        "blockquote",
        "> Create tests/quoted.py",
        (),
        [],
    ),
    # A path in a code block or inline code never counts.
    (
        "fenced-code-block",
        "```\nCreate tests/code.py\n```",
        (),
        [],
    ),
    (
        "fenced-code-block-marker",
        "~~~\ntests/code.py (new file)\n~~~",
        (),
        [],
    ),
    (
        "inline-code",
        "Create `tests/code.py`",
        (),
        [],
    ),
    # A sentence about what happened earlier never counts.
    (
        "earlier-sentence",
        "Earlier, tests/old.py (new file) was created.",
        (),
        [],
    ),
    (
        "earlier-without-past-verb",
        "Earlier, tests/old.py (new file).",
        (),
        [],
    ),
    (
        "previous-run-sentence",
        "The previous run created tests/old.py (new file).",
        (),
        [],
    ),
    (
        "past-tense-sentence",
        "The coder added tests/old.py (new file).",
        (),
        [],
    ),
    # Wildcards and placeholders never count.
    (
        "wildcard-star",
        "Files that may change: tests/*.py (new file)",
        (),
        [],
    ),
    (
        "wildcard-question",
        "Create tests/new_?.py",
        (),
        [],
    ),
    (
        "placeholder-angle",
        "Create tests/<name>.py",
        (),
        [],
    ),
    (
        "placeholder-braces",
        "Create tests/{name}.py",
        (),
        [],
    ),
    (
        "placeholder-brackets",
        "Files that may change: tests/[name].py (new file)",
        (),
        [],
    ),
    (
        "placeholder-dots",
        "Create tests/.../new.py",
        (),
        [],
    ),
    (
        "placeholder-variable",
        "Create tests/$NAME.py",
        (),
        [],
    ),
    (
        "indented-code-block",
        "    Create tests/code.py",
        (),
        [],
    ),
    # Paths that lead out of the work folder are ignored.
    (
        "parent-traversal",
        "Files that may change: ../outside.py (new file)",
        (),
        [],
    ),
    (
        "nested-traversal",
        "Create tests/../../outside.py",
        (),
        [],
    ),
    (
        "absolute-path",
        "Create /tmp/outside.py",
        (),
        [],
    ),
    (
        "home-path",
        "Create ~/.config/new.py",
        (),
        [],
    ),
]


@pytest.mark.parametrize(
    ("ticket", "existing", "expected"),
    [(ticket, existing, expected) for _, ticket, existing, expected in CASES],
    ids=[case_id for case_id, _, _, _ in CASES],
)
def test_promised_file_forms(ticket, existing, expected, tmp_path):
    workspace = tmp_path / "work"
    workspace.mkdir()
    for relative in existing:
        target = workspace / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("present\n", encoding="utf-8")

    assert missing_promised_files(ticket, workspace) == expected


def test_symlink_leading_out_of_the_folder_is_ignored(tmp_path):
    workspace = tmp_path / "work"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (workspace / "linked").symlink_to(outside, target_is_directory=True)

    assert missing_promised_files("Create linked/new.py", workspace) == []
