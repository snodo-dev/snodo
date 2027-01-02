"""Init command - Initialize Snodo project structure.

FILE: snodo/cli/commands/init_cmd.py
"""

import logging
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Optional
import typer
import yaml
from rich.console import Console
from rich.panel import Panel

from snodo.cli.commands import PROTOCOL_TEMPLATES, list_templates, template_display_name
from snodo.infrastructure.state import ProjectState, write_state

_logger = logging.getLogger(__name__)


def register(app: typer.Typer) -> None:
    """Register top-level CLI commands onto app (called by discovery loop)."""

    @app.command()
    def init(
        template: Optional[str] = typer.Option(
            None, "--template", "-t", help="Protocol template (e.g. solo, team, 2+n, intent, greenfield)",
        ),
        force: bool = typer.Option(
            False, "--force", "-f", help="Overwrite existing .snodo/ directory",
        ),
        mode: Optional[str] = typer.Option(
            None, "--mode", "-m", help="Starting mode (skips interactive picker)",
        ),
        project_id: Optional[str] = typer.Option(
            None, "--project-id", help="Override the project identity (caches with scope 'override')",
        ),
        force_keygen: bool = typer.Option(
            False, "--force-keygen", help="Force-regenerate RS256 signing keypair",
        ),
        yes: bool = typer.Option(
            False, "--yes", "-y", help="Skip the trusted-repository consent prompt",
        ),
        no_input: bool = typer.Option(
            False, "--no-input", help="Skip the trusted-repository consent prompt (alias for --yes)",
        ),
        test_command: Optional[str] = typer.Option(
            None, "--test-command", "-c", help="Test command for quality validation (e.g. 'pytest', 'npm test')",
        ),
        delivery: Optional[str] = typer.Option(
            None, "--delivery", help="Verified-work delivery: local_merge, push_branch, change_request, or leave_unmerged",
        ),
    ):
        """Initialize Snodo project structure."""
        args = SimpleNamespace(
            template=template,
            force=force,
            mode=mode,
            project_id=project_id,
            force_keygen=force_keygen,
            yes=yes,
            no_input=no_input,
            test_command=test_command,
            delivery=delivery,
        )
        return init_command(args)




def _select_template(args) -> str:
    """Select protocol template from flag or interactive prompt.

    Returns:
        The selected template YAML string.
    """
    template_name = getattr(args, "template", None)

    if template_name:
        if template_name not in PROTOCOL_TEMPLATES:
            available = ", ".join(list_templates())
            print(
                f"Error: Unknown template '{template_name}'. "
                f"Available templates: {available}",
                file=sys.stderr,
            )
            raise SystemExit(1)
        return PROTOCOL_TEMPLATES[template_name]

    # Interactive prompt — generated from the registry so it can never omit a
    # shipped template. Invalid selections re-prompt rather than substituting.
    names = list_templates()
    print("Choose protocol template:")
    for i, name in enumerate(names, start=1):
        print(f"  {i}. {name:<16} - {template_display_name(name)}")

    while True:
        try:
            choice = input(f"Select [1-{len(names)}]: ").strip()
        except KeyboardInterrupt:
            print("\nAborted: initialization cancelled.", file=sys.stderr)
            # Deliberate cancellation, not a fault being wrapped: the
            # KeyboardInterrupt carries nothing the operator needs.
            raise SystemExit(1) from None
        except (EOFError, OSError):
            available = ", ".join(list_templates())
            print(
                "\nError: --template option is required in a non-interactive context.\n"
                f"Available templates: {available}",
                file=sys.stderr,
            )
            # The message above is the whole diagnosis; the EOF/OSError adds
            # nothing an operator can act on.
            raise SystemExit(1) from None

        try:
            idx = int(choice) - 1
        except ValueError:
            idx = -1
        if 0 <= idx < len(names):
            return PROTOCOL_TEMPLATES[names[idx]]
        print(f"Invalid choice: {choice!r}. Choose 1-{len(names)}.", file=sys.stderr)


def _detect_test_command(project_dir: Path) -> Optional[str]:
    """Detect a supported stack's runnable test command from its root markers."""
    if (project_dir / "package.json").is_file():
        try:
            package = json.loads((project_dir / "package.json").read_text(encoding="utf-8"))
            test_script = package.get("scripts", {}).get("test")
        except (OSError, ValueError, AttributeError):
            test_script = None
        if isinstance(test_script, str) and test_script.strip():
            for lockfile, manager in (
                ("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"),
                ("bun.lock", "bun"), ("bun.lockb", "bun"),
            ):
                if (project_dir / lockfile).exists():
                    return f"{manager} test"
            return "npm test"
    if any((project_dir / marker).is_file() for marker in ("pyproject.toml", "setup.py", "setup.cfg")):
        return "pytest"
    if (project_dir / "go.mod").is_file():
        return "go test ./..."
    if (project_dir / "Cargo.toml").is_file():
        return "cargo test"
    if (project_dir / "Makefile").is_file():
        return "make test"
    return None


def _configure_test_command(args, template_raw: str, project_dir: Path) -> str:
    """Infer, prompt for, or apply --test-command to protocol template YAML."""
    cli_cmd = getattr(args, "test_command", None)
    detected_cmd = _detect_test_command(project_dir) if not cli_cmd else None
    test_cmd = cli_cmd or detected_cmd

    if cli_cmd:
        print(f"Test command: using explicit --test-command '{cli_cmd}'.")
    elif detected_cmd:
        stack = {
            "pytest": "Python", "npm test": "Node/TypeScript", "pnpm test": "Node/TypeScript",
            "yarn test": "Node/TypeScript", "bun test": "Node/TypeScript",
            "go test ./...": "Go", "cargo test": "Rust", "make test": "Makefile",
        }.get(detected_cmd, "project")
        print(f"Detected {stack}; test command: {detected_cmd}.")

    if (
        not test_cmd
        and sys.stdin.isatty()
        and not getattr(args, "yes", False)
        and not getattr(args, "no_input", False)
    ):
        try:
            user_input = input("Test command (e.g. 'pytest', 'npm test', or press Enter to skip): ").strip()
            if user_input:
                test_cmd = user_input
        except (EOFError, KeyboardInterrupt):
            pass

    if not test_cmd:
        print("No supported test stack detected; keeping the template's default test command.")
        return template_raw

    from snodo.validators.quality import NOOP_TEST_COMMAND

    placeholders = {"REPLACE_ME", NOOP_TEST_COMMAND}

    try:
        data = yaml.safe_load(template_raw)
        if isinstance(data, dict) and "validators" in data:
            updated = False
            for v in data["validators"]:
                if v.get("validator_type") == "quality" or v.get("validator_id") == "quality":
                    tooling = v.setdefault("tooling", {})
                    current_tc = tooling.get("test_command")
                    if not current_tc or current_tc in placeholders:
                        tooling["test_command"] = test_cmd
                        updated = True
            if updated:
                return yaml.dump(data, sort_keys=False)
    except Exception as e:
        _logger.debug("Could not inject test command into template: %s", e)

    return template_raw


_DELIVERY_CHOICES = ("local_merge", "push_branch", "change_request", "leave_unmerged")


def _configure_delivery(args, template_raw: str) -> str:
    """Apply an explicit or interactive delivery preference to the template."""
    data = yaml.safe_load(template_raw)
    modes = data.get("modes", []) if isinstance(data, dict) else []
    producer = next((mode for mode in modes if mode.get("mode_id") == "producer"), None)
    default = (producer or {}).get("delivery") or data.get("delivery") or data.get("execution", {}).get("delivery")
    selected = getattr(args, "delivery", None)
    if selected is not None and selected not in _DELIVERY_CHOICES:
        choices = ", ".join(_DELIVERY_CHOICES)
        print(f"Error: Invalid delivery '{selected}'. Choose one of: {choices}.", file=sys.stderr)
        raise SystemExit(1)

    interactive = (
        selected is None
        and sys.stdin.isatty()
        and not getattr(args, "yes", False)
        and not getattr(args, "no_input", False)
    )
    if interactive:
        default_text = default or "leave_unmerged"
        reason = (
            "the template keeps producer work separate for human review"
            if default_text == "leave_unmerged"
            else f"the template selects {default_text} for verified producer work"
        )
        print(f"Template default: {default_text}; {reason}.")
        print("Choose what happens to verified producer work:")
        for choice in _DELIVERY_CHOICES:
            print(f"  {choice}" + (" [default]" if choice == default_text else ""))
        answer = input(f"Delivery [{default_text}]: ").strip()
        selected = answer or default_text
        if selected not in _DELIVERY_CHOICES:
            choices = ", ".join(_DELIVERY_CHOICES)
            print(f"Error: Invalid delivery '{selected}'. Choose one of: {choices}.", file=sys.stderr)
            raise SystemExit(1)

    if selected is None:
        return template_raw
    if producer is None:
        print("Error: Selected template has no producer mode for delivery configuration.", file=sys.stderr)
        raise SystemExit(1)
    if selected == "leave_unmerged":
        producer.pop("delivery", None)
    else:
        producer["delivery"] = selected
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def _record_template_provenance(template_raw: str, template_name: str) -> str:
    """Add init provenance to YAML without re-serializing template comments."""
    from snodo.version import __version__

    data = yaml.safe_load(template_raw)
    metadata = data.get("metadata") or {}
    metadata["template_name"] = template_name
    metadata["snodo_version"] = __version__

    lines = template_raw.splitlines(keepends=True)
    metadata_line = next(
        (index for index, line in enumerate(lines) if line.startswith("metadata:") or line.startswith("metadata: ")),
        None,
    )
    if metadata_line is None:
        suffix = "" if not template_raw or template_raw.endswith("\n") else "\n"
        return f"{template_raw}{suffix}metadata:\n  template_name: {template_name}\n  snodo_version: {__version__}\n"

    lines[metadata_line + 1:metadata_line + 1] = [
        f"  template_name: {template_name}\n",
        f"  snodo_version: {__version__}\n",
    ]
    return "".join(lines)


def _is_existing_codebase(project_dir: Path) -> bool:
    """Whether the checkout already contains project files beyond git/snodo state."""
    return any(
        child.name not in {".git", ".snodo"} and child.name != "__pycache__"
        for child in project_dir.iterdir()
    )


def _run_interactive_onboarding(project_dir: Path) -> None:
    """Compose the existing survey, intake, and readiness command paths."""
    from snodo.cli.commands.survey_cmd import survey_command
    from snodo.cli.commands.intake_cmd import intake_command
    from snodo.cli.commands.ready_cmd import ready_command

    detected = _detect_test_command(project_dir)
    if detected is None:
        # There is no stack or command to confirm; preserve init's existing
        # prompts for repositories whose test setup is not recognized.
        return
    stack = {
        "pytest": "Python", "npm test": "Node/TypeScript", "pnpm test": "Node/TypeScript",
        "yarn test": "Node/TypeScript", "bun test": "Node/TypeScript",
        "go test ./...": "Go", "cargo test": "Rust",
    }.get(detected, "an unrecognized stack")
    print(f"Detected stack: {stack}; test command: {detected or 'not detected'}.")
    if typer.confirm("Continue with this detected stack?", default=True):
        print("\nRepository survey")
        if typer.confirm("Run snodo survey now?", default=True):
            survey_command(SimpleNamespace(json=False, agent="auto"))

        print("\nDecision-record intake")
        if typer.confirm("Ingest existing decision records into validator criteria?", default=False):
            intake_command(SimpleNamespace(
                validator=None, json=False, accept_all=False, reject_all=False, no_input=False,
            ))

        print("\nReadiness check")
        if typer.confirm("Run snodo ready now?", default=True):
            ready_command(SimpleNamespace(mode=None, protocol=".snodo/protocol.yml", json=False))

    print("\nNext steps:")
    print('  1. Try a mock run: snodo run --mock "describe a small task"')
    print("  2. Start a guided first task: snodo start")
    print('  3. Start your first real run: snodo run "describe your task"')


def _pick_mode(args, modes: list, default_mode: str) -> str:
    """Interactive mode picker. Returns selected mode_id.

    Skips picker when:
    - --mode <m> passed (validated against available modes)
    - Not a TTY (piped / CI — keep default silently)
    """
    cli_mode = getattr(args, "mode", None)

    # Build mode_id -> info lookup
    mode_info: dict = {}
    for m in modes:
        mid = m.get("mode_id", "")
        name = m.get("name", mid)
        tools = m.get("tools", [])
        mode_info[mid] = {"name": name, "tools": tools}

    if cli_mode:
        if cli_mode not in mode_info:
            available = ", ".join(sorted(mode_info.keys()))
            print(
                f"Error: Mode '{cli_mode}' not in protocol. "
                f"Available: {available}",
                file=sys.stderr,
            )
            raise SystemExit(1)
        return cli_mode

    # Non-TTY → keep default silently (CI / piped)
    if not sys.stdin.isatty():
        return default_mode

    # Single-mode protocol → no choice needed
    if len(mode_info) <= 1:
        return default_mode

    # Interactive picker
    print()
    print("Select your starting mode:")
    mode_ids = sorted(mode_info.keys())
    default_idx = mode_ids.index(default_mode) if default_mode in mode_ids else 0

    for i, mid in enumerate(mode_ids):
        info = mode_info[mid]
        tools_str = ", ".join(info["tools"]) if info["tools"] else "none"
        marker = "  [default]" if mid == default_mode else ""
        print(f"  {i + 1}. {info['name']} ({mid})  tools: {tools_str}{marker}")

    try:
        choice = input(f"Select [1-{len(mode_ids)}, default={default_idx + 1}]: ").strip()
        if not choice:
            return default_mode
        idx = int(choice) - 1
        if 0 <= idx < len(mode_ids):
            return mode_ids[idx]
    except (ValueError, KeyboardInterrupt):
        pass

    print(f"Using default: {default_mode}")
    return default_mode


CONSENT_WARNING = (
    "snodo runs AI agents that execute code in this repository — "
    "including your test and build commands. Only continue if this "
    "repository is yours or you trust its contents."
)

_CONSENT_TITLE = "Trusted repository"
_CONSENT_FOOTER = "ADR 014 · SECURITY.md"

GITIGNORE_ENTRY = ".snodo/"
SNODO_GITIGNORE_ENTRIES = (
    ".snodo/",
    "!.snodo/",
    ".snodo/*",
    "!.snodo/protocol.yml",
    "!.snodo/plans/",
    "!.snodo/plans/**",
)


def _consent_console() -> Console:
    """Return a Rich console that degrades to plain output appropriately.

    ``force_terminal=False`` (the default) lets Rich auto-detect a TTY and
    honour NO_COLOR / non-TTY, so piped or CI output is plain.
    """
    return Console()


def _confirm_consent(args) -> bool:
    """Gate init behind explicit trusted-repository consent.

    Returns True if the user consents (or passed --yes/--no-input),
    False to abort. Never writes anything before this returns True.

    Non-TTY stdin without an explicit flag fails with guidance to use
    --yes, rather than hanging or silently defaulting.
    """
    if getattr(args, "yes", False) or getattr(args, "no_input", False):
        return True

    console = _consent_console()

    # Render the warning as a deliberate gate, not log output.
    panel = Panel(
        CONSENT_WARNING,
        title=_CONSENT_TITLE,
        border_style="yellow",
        expand=False,
        padding=(1, 2),
    )
    console.print(panel, highlight=False)
    console.print(_CONSENT_FOOTER, style="dim", justify="right")

    if not sys.stdin.isatty():
        print(
            "Error: refusing to continue — standard input is not a terminal. "
            "Re-run with --yes to acknowledge the trusted-repository model.",
            file=sys.stderr,
        )
        return False

    try:
        answer = console.input("Continue? [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""

    if answer not in ("y", "yes"):
        print("Aborted: no files were created.", file=sys.stderr)
        return False
    return True


def _ensure_gitignore_entry(gitignore_path: Path, entry: str = GITIGNORE_ENTRY) -> bool:
    """Ensure .gitignore contains exactly one entry for the given path.

    Creates .gitignore if absent; appends the entry if missing; never
    duplicates an existing entry.

    Returns True if the entry was added, False if already present.
    """
    existing = ""
    if gitignore_path.exists():
        existing = gitignore_path.read_text()

    norm_entry = entry.strip()
    norm_no_slash = norm_entry.rstrip("/")
    if any(line.strip() in (norm_entry, norm_no_slash) for line in existing.splitlines()):
        return False

    prefix = ""
    if existing and not existing.endswith("\n"):
        prefix = "\n"

    with gitignore_path.open("a") as f:
        f.write(prefix + norm_entry + "\n")
    return True


def _ensure_snodo_gitignore_entries(gitignore_path: Path) -> bool:
    """Keep authored Snodo files visible while ignoring local machine state.

    A repository with the old broad ``.snodo/`` rule is left unchanged.  That
    preserves the operator's existing decision not to track any Snodo files;
    opting into tracked protocol and plan files is deliberately explicit.
    """
    existing = gitignore_path.read_text() if gitignore_path.exists() else ""
    lines = {line.strip() for line in existing.splitlines()}
    if GITIGNORE_ENTRY in lines or GITIGNORE_ENTRY.rstrip("/") in lines:
        return False

    prefix = "" if not existing or existing.endswith("\n") else "\n"
    with gitignore_path.open("a") as f:
        f.write(prefix + "\n".join(SNODO_GITIGNORE_ENTRIES) + "\n")
    return True


def _commit_gitignore(repo, gitignore_path: Path) -> bool:
    """Commit .gitignore so `git clean` cannot remove it (and then .snodo/ or local home).

    An untracked .gitignore is itself a `git clean -fd` target: the first
    clean removes it, the second removes the now-unignored .snodo/ or local home —
    destroying the project id, session store and audit chain, and exposing credentials.
    Committing it makes the ignore durable.

    Only .gitignore is staged and committed; any other staged or unstaged
    changes are left untouched. Returns True on success, False when the commit
    cannot be made (no identity, unborn branch, hook failure, ...), in which
    case the caller warns rather than failing init.
    """
    try:
        status = repo.git.status("--porcelain", "--", str(gitignore_path)).strip()
        if not status:
            return True  # already tracked and clean — nothing to do

        repo.git.add(str(gitignore_path))
        repo.git.commit("-m", "chore: ignore .snodo/", "--", str(gitignore_path))
        return True
    except Exception:
        # Best-effort: leave the working tree as it was (unstage our add).
        try:
            repo.git.reset("--", str(gitignore_path))
        except Exception as e:
            _logger.debug("Could not unstage .gitignore after failed commit: %s", e)
        return False


def init_command(args) -> int:
    """Initialize Snodo project structure."""
    from snodo.infrastructure.paths import resolve_project_root

    # Hard-block: refuse to initialise at home directory or system roots
    from pathlib import Path as _Path
    from snodo.project import _is_system_root_or_temp
    if _Path.cwd().resolve() == _Path.home().resolve():
        print(
            "Error: Cannot initialise a Snodo project at your home directory. "
            "Create a project directory first.",
            file=sys.stderr,
        )
        return 1
    if _is_system_root_or_temp(_Path.cwd()):
        print(
            "Error: Cannot initialise a Snodo project at system root directory. "
            "Create a project directory first.",
            file=sys.stderr,
        )
        return 1

    # Git requirement: check .git exists in project root or any parent
    try:
        from git import InvalidGitRepositoryError
        from snodo.tools.git import open_repo
        with open_repo(str(Path.cwd())) as repo:
            repo_top = repo.working_tree_dir
    except (InvalidGitRepositoryError, ImportError):
        print("Error: snodo requires a git repository. Run 'git init' first.",
              file=sys.stderr)
        return 1

    # A repository has one .snodo folder, in its top folder. A linked
    # worktree and a submodule are top folders of their own.
    if repo_top is not None:
        cwd = Path.cwd().resolve()
        top = Path(repo_top).resolve()
        if cwd != top:
            print(
                f"Error: {cwd} is inside the git repository whose top folder is {top}. "
                "Snodo is set up there, in the top folder of the repository. "
                "To work with parts of a repository, declare them as `modules` "
                "in .snodo/protocol.yml.",
                file=sys.stderr,
            )
            return 1

    # Nested-init guard: refuse if a parent directory already has .snodo
    parent_root = resolve_project_root(str(Path.cwd().parent))
    if parent_root is not None and not args.force:
        print(
            f"Error: Already inside a Snodo project rooted at {parent_root}. "
            "Nested .snodo is not allowed. Use --force to override.",
            file=sys.stderr,
        )
        return 1

    snodo_dir = Path(".snodo")
    existing_protocol = snodo_dir / "protocol.yml"

    if snodo_dir.exists():
        if not args.force:
            if existing_protocol.exists():
                requested_project_id = getattr(args, "project_id", None)
                if requested_project_id:
                    try:
                        from snodo.project import cache_project_id
                        cache_project_id(".", requested_project_id, "override")
                    except Exception as e:
                        print(
                            f"Error: Could not set project id: {e}",
                            file=sys.stderr,
                        )
                        return 1
                    print(f"Project ID:  {requested_project_id} (override)")
                    print("Protocol left unchanged: .snodo/protocol.yml")
                    print('Next step: snodo start, or snodo run "your task description"')
                    return 0
                print(
                    "Error: .snodo/protocol.yml already exists. This project is "
                    "already set up and ready.\n"
                    "Next step: snodo start, or snodo run \"your task description\".\n"
                    "To replace the project rules, run 'snodo init --force'.",
                    file=sys.stderr,
                )
                return 1
            print("Error: .snodo/ already exists. Use --force to overwrite.", file=sys.stderr)
            return 1
        print("Warning: Overwriting existing .snodo/ directory")

    # Resolve and verify the template BEFORE any write — a failed init must
    # leave the directory as it found it.  This also surfaces an unknown
    # --template (or a broken shipped template) before touching disk.
    template = _select_template(args)
    template_name = getattr(args, "template", None)
    if template_name is None:
        template_name = next(name for name, raw in PROTOCOL_TEMPLATES.items() if raw == template)
    try:
        from snodo.compiler.models import Protocol
        from snodo.compiler.verifier import verify_protocol, ProtocolWellFormednessError
        template_data = yaml.safe_load(template)
        protocol = Protocol(**template_data)
        result = verify_protocol(protocol)
        if not result.passed:
            raise ProtocolWellFormednessError(result.errors)
        for warning in result.warnings:
            print(f"Warning: {warning}", file=sys.stderr)
    except Exception as e:
        print(f"Error: Template is not a valid protocol: {e}", file=sys.stderr)
        return 1

    # Trusted-repository consent gate — must run before any file write.
    if not _confirm_consent(args):
        return 1

    # Remember whether the repository already had history so the closing
    # notice can word its commit advice truthfully after setup.
    from snodo.start.project_checks import has_commits
    repo_had_commit = has_commits(Path.cwd())

    template = _configure_test_command(args, template, Path.cwd())
    template = _configure_delivery(args, template)
    template = _record_template_provenance(template, template_name)

    try:
        snodo_dir.mkdir(exist_ok=True)
        print(f"Created {snodo_dir}/")
    except Exception as e:
        print(f"Error: Failed to create .snodo/ directory: {e}", file=sys.stderr)
        return 1

    # .snodo/ hygiene: keep machine state out of git, but expose authored
    # protocol and plan specifications for review and history.
    try:
        if _ensure_snodo_gitignore_entries(Path(".gitignore")):
            print("Added .snodo/ machine-state rules to .gitignore")
    except Exception as e:
        print(f"Warning: Could not update .gitignore: {e}", file=sys.stderr)

    # Repository-local home hygiene: keep credentials and tokens out of git.
    try:
        from snodo.paths import get_project_local_home_rel
        local_home_rel = get_project_local_home_rel(Path.cwd())
        if local_home_rel:
            home_entry = f"{local_home_rel}/" if not local_home_rel.endswith("/") else local_home_rel
            if home_entry != ".snodo/":
                if _ensure_gitignore_entry(Path(".gitignore"), home_entry):
                    print(f"Added {home_entry} to .gitignore")
    except Exception as e:
        print(f"Warning: Could not update .gitignore for local home: {e}", file=sys.stderr)

    # Commit .gitignore so `git clean -fd` cannot remove it and then .snodo/.
    # An untracked .gitignore is itself a clean target: the first clean removes
    # it, the second removes the now-unignored .snodo/ (project id, sessions,
    # audit chain). Committing makes the ignore durable.
    try:
        from snodo.tools.git import open_repo
        with open_repo(str(Path.cwd())) as repo:
            committed = _commit_gitignore(repo, Path(".gitignore"))
        if not committed:
            print(
                "Warning: Could not commit .gitignore — .snodo/ is ignored but "
                "the ignore is not yet durable. Commit .gitignore (or run "
                "'git add .gitignore && git commit') so 'git clean -fd' cannot "
                "remove .snodo/.",
                file=sys.stderr,
            )
    except Exception as e:
        print(f"Warning: Could not commit .gitignore: {e}", file=sys.stderr)
    # Resolve and cache project identity
    try:
        from snodo.config import ConfigManager
        config_data = {}
        try:
            config_data = ConfigManager().load()
        except Exception as e:
            _logger.debug("Could not load config for project id resolution: %s", e)
        
        cfg_project_id = config_data.get("project.id") or config_data.get("project_id")
        explicit_id = getattr(args, "project_id", None)
        project_json = snodo_dir / "project.json"

        if explicit_id:
            pid = explicit_id
            scope = "override"
        elif cfg_project_id and not project_json.exists():
            pid = cfg_project_id
            scope = "override"
        else:
            # Re-read the repository's identity so --force keeps the id the
            # folder already has (and promotes a local id if a remote appeared)
            # instead of minting a new local uuid on every run.
            from snodo.project import get_project_id
            pid, scope = get_project_id(".")
            
        from snodo.project import cache_project_id
        cache_project_id(".", pid, scope)
        print(f"Project ID:  {pid} ({scope})")
    except Exception as e:
        print(f"Warning: Could not initialize project identity: {e}", file=sys.stderr)

    protocol_file = snodo_dir / "protocol.yml"
    try:
        protocol_file.write_text(template + "\n")
        print(f"Created {protocol_file}")
    except Exception as e:
        print(f"Error: Failed to create protocol.yml: {e}", file=sys.stderr)
        return 1

    # Write .snodo/state.json — set current_mode from protocol.initial_mode
    # Ctrl-C safe: this write IS the state; no subsequent prompt can kill it.
    try:
        data = yaml.safe_load(template)
        initial_mode = data.get("initial_mode", "")
        modes = data.get("modes", [])
        if initial_mode:
            write_state(".", ProjectState(current_mode=initial_mode))

            # Interactive mode picker (or --mode flag skips it)
            selected_mode = _pick_mode(args, modes, initial_mode)
            if selected_mode and selected_mode != initial_mode:
                write_state(".", ProjectState(current_mode=selected_mode))
            print(f"Active mode: {selected_mode or initial_mode}")
    except Exception as e:
        print(f"Warning: Could not write state.json: {e}", file=sys.stderr)

    # Generate RS256 keypair for HI-CTRL decision record signing
    try:
        from snodo.infrastructure.signing_keys import generate_keypair, keypair_exists
        force_keygen = getattr(args, "force_keygen", False)
        keys_existed = keypair_exists() and not force_keygen
        priv_path, pub_path = generate_keypair(force=force_keygen)
        if keys_existed:
            print("Using existing RS256 keypair:")
            print(f"  Private: {priv_path}")
            print(f"  Public:  {pub_path}")
        elif Path(priv_path).exists():
            print("RS256 keypair generated:")
            print(f"  Private: {priv_path}")
            print(f"  Public:  {pub_path}")
        else:
            print(
                f"Keeping existing public key {pub_path}: this machine can check "
                "approvals but cannot sign them."
            )
    except Exception as e:
        print(f"Warning: Could not generate signing keys: {e}", file=sys.stderr)

    # Check Docker availability for opencode adapter
    try:
        from snodo.coders.opencode_container import OpenCodeContainer
        oc = OpenCodeContainer()
        if oc.is_available():
            if not oc.image_exists():
                print()
                print("OpenCode adapter: Docker detected. Build the image with:")
                print("  docker build -t snodo-opencode:latest -f docker/Dockerfile.opencode docker")
            else:
                print()
                print("OpenCode adapter: Docker + image ready.")
            print("  Note: the opencode coder is EXPERIMENTAL — no per-turn progress")
            print("  or usage/cost records, and not used by any shipped template.")
        else:
            print()
            print(
                "OpenCode adapter: Docker is only needed for the opencode container; "
                "install Docker to run it. The opencode-cli coder works without Docker."
            )
    except ImportError:
        pass  # docker-py not installed — skip check silently

    print("\nSnodo initialized successfully!")
    # Setup can itself create the first commit, so inspect the final state.
    from snodo.start.project_checks import ProjectCheck, check_folder, uncommitted_paths

    failed_checks = [check for check in check_folder(Path.cwd()) if not check.ok]
    paths = uncommitted_paths(Path.cwd())
    if paths and has_commits(Path.cwd()):
        # The first-commit check already supplies instructions when HEAD is
        # still unborn. Otherwise, flag project changes left after setup; the
        # newly written protocol on its own is not a reason to warn.
        project_paths = [path for path in paths if path != ".snodo/protocol.yml"]
        if not project_paths:
            sentence = None
        elif not repo_had_commit:
            sentence = "Your files and the protocol have not been committed yet."
        elif ".snodo/protocol.yml" in paths:
            sentence = "Your files and the protocol have uncommitted changes."
        else:
            sentence = "Your project has uncommitted files."
        if sentence:
            commands = ("git add -A", 'git commit -m "Initial commit"')
            if repo_had_commit:
                commands = ("git add -A", 'git commit -m "Commit project files"')
            failed_checks.append(ProjectCheck(sentence, False, commands))
    if failed_checks:
        print("\nBefore your first run:")
        for check in failed_checks:
            print(f"  {check.sentence}")
            for command in check.commands:
                print(f"    {command}")

    print("\nNext steps:")
    print("  1. Configure provider credentials (e.g. set OPENAI_API_KEY or run 'snodo config add <provider> <key>')")
    print("  2. Edit .snodo/protocol.yml to customize your protocol")
    print("  3. Start a guided first task: snodo start")
    print("  4. Run: snodo run \"your task description\"")

    if (
        _is_existing_codebase(Path.cwd())
        and sys.stdin.isatty()
        and not getattr(args, "yes", False)
        and not getattr(args, "no_input", False)
    ):
        _run_interactive_onboarding(Path.cwd())

    return 0
