"""Decision-record commands — collect and check the rules agents read.

FILE: snodo/cli/commands/adr_cmd.py

``snodo adr rules`` reads the decision records in the project's decisions
folder and writes the rules of every record in force into
``adr_protocol_rules.yml`` in that folder.  ``snodo adr rules --check`` writes
nothing and exits non-zero when the file is out of date or a record in force
has no Rules section.  ``snodo adr rules --draft`` asks a model for suggested
rules for records without a Rules section and writes only what a person
accepts (see ``adr_draft.py``).  The collect and check forms use no model or
network call, and the file is replaced atomically so a reader never sees half
of it.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from typing import List, Optional

import typer

COMMAND_NAME = "adr"
app = typer.Typer(
    invoke_without_command=True,
    help="Work with decision records and their rules",
    hidden=True,
)

_OUTPUT_NAME = "adr_protocol_rules.yml"
_CANDIDATE_DIRS = (
    "docs/decisions",
    "docs/adr",
    "decisions",
    "adr",
    ".adr/decisions",
)


@app.callback()
def _adr_callback(ctx: typer.Context):
    if ctx.invoked_subcommand is None:
        print(ctx.get_help())


@app.command(name="rules")
def rules(
    check: bool = typer.Option(
        False,
        "--check",
        help="Report whether adr_protocol_rules.yml is up to date without writing",
    ),
    draft: bool = typer.Option(
        False,
        "--draft",
        help="Ask a model to suggest rules for records with no Rules section",
    ),
    model: Optional[str] = typer.Option(None, "--model", help="Model to use with --draft"),
    accept_all: bool = typer.Option(
        False,
        "--accept-all",
        help="Accept every drafted rule without asking (for scripts)",
    ),
):
    """Write adr_protocol_rules.yml from the decision records, or check it."""
    if check and draft:
        print(
            "Error: --check and --draft cannot be used together.",
            file=sys.stderr,
        )
        raise typer.Exit(code=2)
    if accept_all and not draft:
        print("Error: --accept-all is used only with --draft.", file=sys.stderr)
        raise typer.Exit(code=2)
    if model is not None and not draft:
        print("Error: --model is used only with --draft.", file=sys.stderr)
        raise typer.Exit(code=2)
    if draft:
        from snodo.cli.commands.adr_draft import adr_draft_command

        code = adr_draft_command(accept_all=accept_all, model=model)
        if code:
            raise typer.Exit(code=code)
        return
    code = adr_rules_command(check=check)
    if code:
        raise typer.Exit(code=code)


@app.command(name="link")
def link(
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help="Write the protocol change without asking (for scripts)",
    ),
):
    """Link the protocol to adr_protocol_rules.yml and remove copied rules."""
    from snodo.cli.commands.adr_link import adr_link_command

    code = adr_link_command(yes=yes)
    if code:
        raise typer.Exit(code=code)


def _find_project_root() -> Path:
    """Find the project root without starting the model library."""
    from snodo.infrastructure.paths import resolve_project_root

    resolved = resolve_project_root()
    if resolved:
        return Path(resolved)

    cwd = Path.cwd().resolve()
    for parent in [cwd, *cwd.parents]:
        if (parent / ".snodo").is_dir() or any(
            (parent / candidate).is_dir() for candidate in _CANDIDATE_DIRS
        ):
            return parent
    return cwd


def _atomic_write(path: Path, text: str) -> None:
    """Replace *path* in one step, leaving no partial file for a reader."""
    fd, temp_path = tempfile.mkstemp(prefix=".adr_protocol_rules.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _is_stale(path: Path, text: str) -> bool:
    try:
        return path.read_bytes() != text.encode("utf-8")
    except OSError:
        return True


def _display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _say_missing(missing: List[str]) -> None:
    if not missing:
        return
    print("Records in force with no Rules section:")
    for source in missing:
        print(f"  {source}")
    print(
        "Add a '## Rules' section with one to three short rules to each record "
        "listed above."
    )


def _say_excluded(excluded) -> None:
    for reason in ("replaced", "proposed", "rejected"):
        entries = [entry for entry in excluded if entry.reason == reason]
        if entries:
            files = [entry.source + (f" (by {entry.replaced_by})" if entry.replaced_by else "")
                     for entry in entries]
            print(f"Excluded {reason}: " + ", ".join(files))


def _decision_rules_module():
    """Load decision_rules without running snodo.validators' eager model setup."""
    existing = sys.modules.get("snodo.validators.decision_rules")
    if existing is not None:
        return existing
    if "snodo.validators" in sys.modules:
        from snodo.validators import decision_rules

        return decision_rules

    import importlib.util

    package_spec = importlib.util.find_spec("snodo.validators")
    if package_spec is None or not package_spec.submodule_search_locations:
        from snodo.validators import decision_rules

        return decision_rules
    path = (
        Path(next(iter(package_spec.submodule_search_locations)))
        / "decision_rules.py"
    )
    module_spec = importlib.util.spec_from_file_location(
        "_snodo_decision_rules", path
    )
    module = importlib.util.module_from_spec(module_spec)
    sys.modules[module_spec.name] = module
    module_spec.loader.exec_module(module)
    return module


def adr_rules_command(
    check: bool = False, project_root: Path | None = None
) -> int:
    """Collect decision-record rules into adr_protocol_rules.yml, or check it."""
    from snodo.survey.analyzer import _detect_decision_paths

    decision_rules = _decision_rules_module()
    collect_rules = decision_rules.collect_rules
    render_yaml = decision_rules.render_yaml

    if project_root is None:
        project_root = _find_project_root()
    else:
        project_root = Path(project_root).resolve()
    decision_paths = _detect_decision_paths(project_root)
    if not decision_paths:
        print(
            "No decision records folder was found. Start one by creating "
            "docs/decisions and adding a numbered Markdown record, for example "
            "docs/decisions/001-first-decision.md; the records in the existing "
            "snodo folder are an example."
        )
        return 0

    folder = project_root / decision_paths[0]
    output_path = folder / _OUTPUT_NAME
    display = _display_path(output_path, project_root)

    rule_set = collect_rules(folder, project_root)
    text = render_yaml(rule_set)
    rule_count = sum(len(record.rules) for record in rule_set.records)
    record_count = sum(1 for record in rule_set.records if record.rules)

    if check:
        stale = _is_stale(output_path, text)
        if not stale and not rule_set.missing:
            print(f"{display} is up to date.")
            _say_excluded(rule_set.excluded)
            return 0
        if stale:
            print(f"{display} is out of date. Run 'snodo adr rules' to update it.")
        _say_missing(rule_set.missing)
        _say_excluded(rule_set.excluded)
        return 1

    if _is_stale(output_path, text):
        try:
            _atomic_write(output_path, text)
        except OSError as exc:
            print(f"Error: could not write {display}: {exc}", file=sys.stderr)
            return 1
        print(
            f"Wrote {rule_count} rule(s) from {record_count} record(s) to "
            f"{display}."
        )
    else:
        print(
            f"{display} is up to date ({rule_count} rule(s) from "
            f"{record_count} record(s)); nothing changed."
        )

    _say_missing(rule_set.missing)
    _say_excluded(rule_set.excluded)
    return 0
