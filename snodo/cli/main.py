"""Snodo Developer CLI - Typer-based.

FILE: snodo/cli/main.py

Command implementations live in snodo/cli/commands/*.
This module provides the CLI entry point using Typer.
"""

# ruff: noqa: E402
# The warnings filter must run before any langchain_core import,
# so it sits between stdlib imports and the snodo import block.

import sys
import warnings
from typing import Optional

# TODO: remove once langchain_core fixes pydantic v1 detection on 3.14+
# https://github.com/langchain-ai/langchain/issues/33926
warnings.filterwarnings(
    "ignore",
    category=UserWarning,
    module="langchain_core",
)
# litellm response objects trip a harmless pydantic serializer warning.
warnings.filterwarnings(
    "ignore",
    message="Pydantic serializer warnings",
    category=UserWarning,
    module="pydantic.main",
)

import typer
import click.exceptions
from typer.core import TyperGroup
try:
    from typer._click.exceptions import UsageError  # typer vendors its own click
except ImportError:
    from click.exceptions import UsageError

# Re-export command functions and shared utilities so existing imports keep working
from snodo.cli.commands import DEFAULT_PROTOCOL, SOLO_PROTOCOL, TEAM_PROTOCOL, TWO_PLUS_N_PROTOCOL, INTENT_PROTOCOL, PROTOCOL_TEMPLATES, load_protocol  # noqa: F401
from snodo.cli.commands.init_cmd import init_command  # noqa: F401
from snodo.cli.commands.config_cmd import config_command  # noqa: F401
from snodo.cli.commands.serve_cmd import serve_command  # noqa: F401
from snodo.cli.commands.plan_cmd import plan_command  # noqa: F401
from snodo.cli.commands.job_cmd import job_command  # noqa: F401
from snodo.cli.commands.agent_cmd import agent_command  # noqa: F401
from snodo.cli.commands.dashboard_cmd import dashboard_command  # noqa: F401
from snodo.cli.commands.session_cmd import session_command  # noqa: F401
from snodo.cli.commands.mode_cmd import mode_command  # noqa: F401
from snodo.cli.commands.run_cmd import (  # noqa: F401
    run_command, _execute_task, _fetch_pr_context,
)
from snodo.cli.commands.plan_run import _run_plan  # noqa: F401


class _SnodoGroup(TyperGroup):
    """Keep top-level interactive help branded without changing subcommand help."""

    def format_help(self, ctx, formatter):
        if ctx.parent is None:
            from snodo.cli.banner import colored_wordmark, should_show_wordmark

            if should_show_wordmark():
                print(colored_wordmark())
        super().format_help(ctx, formatter)


app = typer.Typer(
    name="snodo",
    help="Snodo - AI-SDLC Protocol Engine",
    invoke_without_command=True,
    cls=_SnodoGroup,
)

HELP_PANELS = {
    "Daily loop": {"init", "ready", "run", "recon", "review", "status", "logs", "requests", "dashboard"},
    "Work records": {"job", "task", "plan", "intent", "queue", "meta", "worktree", "tracker"},
    "Governance": {"survey", "intake", "validate", "mode", "session", "audit", "authorize"},
    "Setup": {"config", "models", "cloud", "serve", "install", "uninstall", "cache", "protocol", "plugin", "integration"},
    "Advanced": {"agent"},
}


@app.callback()
def _app_callback(
    ctx: typer.Context,
    version: Optional[bool] = typer.Option(
        None, "--version", help="Show version and exit",
        is_eager=True,
    ),
    upgrade: bool = typer.Option(
        False, "--upgrade", help="Upgrade snodo to the latest release and exit",
        is_eager=True,
    ),
    yes: bool = typer.Option(
        False, "--yes", "-y", help="Skip the upgrade confirmation",
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help="Enable verbose debug logging",
        is_eager=True,
    ),
):
    """Snodo - AI-SDLC Protocol Engine."""
    if verbose:
        import logging
        logging.basicConfig(
            level=logging.DEBUG,
            format="%(name)s %(levelname)s %(message)s",
        )

    if upgrade:
        from snodo.version import __version__
        from snodo.cli.update_check import INSTALLER_COMMAND, fetch_latest_version
        from snodo.cli.upgrade import run_upgrade

        raise typer.Exit(code=run_upgrade(
            installed=__version__, latest=fetch_latest_version(),
            command=INSTALLER_COMMAND, assume_yes=yes, is_tty=sys.stdin.isatty(),
        ))

    if version:
        import os
        from snodo.version import __version__
        from snodo.cli.banner import colored_wordmark, should_show_wordmark
        is_tty = should_show_wordmark()
        if is_tty and "NO_COLOR" not in os.environ:
            print(colored_wordmark())
        else:
            print(f"snodo {__version__}")
        if is_tty:
            from snodo.cli.update_check import format_update_notice, get_newer_version

            newer_version = get_newer_version(is_tty=True)
            if newer_version:
                print(
                    format_update_notice(newer_version),
                    file=sys.stderr,
                )
        raise typer.Exit()
    if ctx.invoked_subcommand is None:
        from snodo.cli.banner import colored_wordmark, should_show_wordmark

        is_tty = should_show_wordmark()
        if is_tty:
            print(colored_wordmark())
        from snodo.cli.home_view import render_home_view
        from snodo.cli.spinner import wave_while_silent

        with wave_while_silent("checking the project"):
            home_view = render_home_view(color=is_tty)
        print(home_view, end="")


# === Auto-discovery: mount command modules that expose `app` (group) or `register` (command) ===
# Any snodo/cli/commands/*_cmd.py that defines:
#   • app = typer.Typer(...)  →  mounted as a sub-app (groups)
#   • register(app)           →  called to attach @app.command() decorators (top-level commands)

import pkgutil as _pkgutil
import importlib as _importlib
import snodo.cli.commands as _cli_commands

for _, _mod_name, _ in _pkgutil.iter_modules(_cli_commands.__path__):
    _mod = _importlib.import_module(f"{_cli_commands.__name__}.{_mod_name}")
    _sub_app = getattr(_mod, "app", None)
    if isinstance(_sub_app, typer.Typer):
        _cmd_name = getattr(_mod, "COMMAND_NAME", _mod_name.replace("_cmd", ""))
        _panel = next((panel for panel, members in HELP_PANELS.items() if _cmd_name in members), None)
        app.add_typer(_sub_app, name=_cmd_name, rich_help_panel=_panel)
    _reg = getattr(_mod, "register", None)
    if callable(_reg):
        _reg(app)

# Set panels on directly registered commands as well as mounted sub-apps. Keeping
# the complete inventory here makes newly registered commands visible as ungrouped
# entries, and the CLI contract test requires every command to be assigned.
for _command_info in app.registered_commands:
    _command_name = _command_info.name or typer.main.get_command_name(
        _command_info.callback.__name__,
    )
    _panel = next(
        (panel for panel, members in HELP_PANELS.items() if _command_name in members),
        None,
    )
    _command_info.rich_help_panel = _panel

del _pkgutil, _importlib, _cli_commands, _mod_name, _mod, _sub_app, _cmd_name, _reg


from snodo.cli.slow_commands import add_slow_command_indicators

add_slow_command_indicators(app)


# init is now registered in snodo/cli/commands/init_cmd.py via register(app).


# run is now registered in snodo/cli/commands/run_cmd.py via register(app).


# serve is now registered in snodo/cli/commands/serve_cmd.py via register(app).


# dashboard is now registered in snodo/cli/commands/dashboard_cmd.py via register(app).


# plan sub-app is now defined in snodo/cli/commands/plan_cmd.py
# and mounted automatically by the discovery loop above.


# logs is now registered in snodo/cli/commands/logs_cmd.py via register(app).


# meta is now registered in snodo/cli/commands/meta_cmd.py via register(app).


# models is now registered in snodo/cli/commands/models_cmd.py via register(app).


# recon is now registered in snodo/cli/commands/recon_cmd.py via register(app).


# job sub-app is now defined in snodo/cli/commands/job_cmd.py
# and mounted automatically by the discovery loop above.


# agent sub-app is now defined in snodo/cli/commands/agent_cmd.py
# and mounted automatically by the discovery loop above.


# config sub-app is now defined in snodo/cli/commands/config_cmd.py
# and mounted automatically by the discovery loop above.


# session sub-app is now defined in snodo/cli/commands/session_cmd.py
# and mounted automatically by the discovery loop above.


# mode sub-app is now defined in snodo/cli/commands/mode_cmd.py
# and mounted automatically by the discovery loop above.


# install + uninstall are now registered in snodo/cli/commands/install_cmd.py via register(app).


# authorize is now registered in snodo/cli/commands/authorize_cmd.py via register(app).


# cloud sub-app is now defined in snodo/cli/commands/cloud_cmd.py
# and mounted automatically by the discovery loop above.


# task sub-app is now defined in snodo/cli/commands/task_cmd.py
# and mounted automatically by the discovery loop above.


# === Entry point ===

_COMMAND_TELEMETRY_ROLES = {
    "run": "task",
    "queue": "orchestrator",
    "plan": "plan_runner",
    "recon": "recon",
    "dashboard": "dashboard",
    "serve": "server",
    "agent": "agent",
    "task": "task",
}


def _telemetry_command(argv):
    """Return the command token from *argv* (or sys.argv), ignoring options."""
    arguments = sys.argv[1:] if argv is None else argv
    for token in arguments:
        if not isinstance(token, str) or not token or token.startswith("-"):
            continue
        return token
    return ""


def _telemetry_role(argv):
    return _COMMAND_TELEMETRY_ROLES.get(_telemetry_command(argv), "cli")


def _telemetry_failure(operation, exc):
    """Log a swallowed telemetry failure at debug without output on stdout."""
    try:
        import logging

        logging.getLogger(__name__).debug(
            "cli telemetry %s failed (%s)", operation, type(exc).__name__
        )
    except Exception:
        return


def _start_telemetry(argv):
    """Initialise telemetry once for this process; never fail the command."""
    try:
        from snodo.infrastructure import telemetry

        if telemetry.is_enabled():
            return
        if not telemetry.init_telemetry(_telemetry_role(argv)):
            return
        try:
            from snodo.infrastructure.telemetry_audit import register_audit_listener

            register_audit_listener()
        except Exception as exc:
            _telemetry_failure("register audit listener", exc)
    except Exception as exc:
        _telemetry_failure("init", exc)


def _flush_telemetry():
    """Flush pending telemetry; never raise into the CLI."""
    try:
        from snodo.infrastructure import telemetry

        telemetry.flush_telemetry()
    except Exception as exc:
        _telemetry_failure("flush", exc)


def main(argv=None):
    """Main CLI entry point.

    Args:
        argv: Command-line arguments (for programmatic/test invocation).
              When None, reads from sys.argv.
    """
    # Import before app() runs: a task worktree can be removed during the run,
    # and a lazy import afterwards then fails and turns a merged task into exit 1.
    from snodo.cli.stdio_shutdown import exit_stdio_if_disconnected

    _start_telemetry(argv)
    try:
        try:
            result = app(args=argv, standalone_mode=False)
            exit_code = result if isinstance(result, int) else 0
            if argv is None:
                arguments = sys.argv[1:]
                if "serve" in arguments:
                    serve_index = arguments.index("serve")
                    serve_arguments = arguments[serve_index + 1:]
                    transport = "stdio"
                    for index, argument in enumerate(serve_arguments):
                        if argument == "--transport" and index + 1 < len(serve_arguments):
                            transport = serve_arguments[index + 1]
                            break
                        if argument.startswith("--transport="):
                            transport = argument.partition("=")[2]
                            break
                    exit_stdio_if_disconnected(transport)
            return exit_code
        except SystemExit:
            raise
        except UsageError as e:
            print(f"Error: {e.format_message()}", file=sys.stderr)
            print("Run 'snodo --help' to see available commands.",
                  file=sys.stderr)
            return 2
        except click.exceptions.ClickException:
            raise SystemExit(2) from None  # Click exception message already rendered; exit signal only
    finally:
        _flush_telemetry()


if __name__ == "__main__":
    sys.exit(main())
