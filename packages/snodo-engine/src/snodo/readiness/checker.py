"""Readiness assessment engine — derives scaffolding requirements from compiled protocol.

FILE: snodo/readiness/checker.py

Readiness is a property of the method scaffolding relative to the configured
protocol, never of the codebase.

Derives checks dynamically from the compiled Protocol:
- Architecture validators -> decision records committed in git
- Quality validators -> resolvable test command (in protocol or committed marker file)
- Path citations in validator criteria -> paths present and committed in git
- Coder configurations -> configuration files committed in git
- Workstation checks (binaries on PATH, environment variables) -> reported separately, unscored

Ordering: cheapest fix at highest severity first.
"""

import logging
import re
import shlex
import shutil
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from git import InvalidGitRepositoryError, NoSuchPathError, Repo

from snodo.compiler.models import Protocol
from snodo.readiness.models import (
    FindingSeverity,
    ReadinessAssessment,
    ReadinessFinding,
    ReadinessKind,
)
from snodo.survey.analyzer import _detect_decision_paths

_logger = logging.getLogger(__name__)


def _test_command_runners(command: str) -> List[str]:
    """Return plausible executable names from shell simple commands."""
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars="();<>|&!{}")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return []

    separators = {";", "|", "||", "&", "&&", "(", ")", "{", "}"}
    builtins = {
        "!", "[", ":", ".", "break", "cd", "continue", "eval", "exec",
        "exit", "export", "false", "read", "return", "set", "shift", "test",
        "times", "trap", "true", "umask", "unset", "wait",
    }
    runners: List[str] = []
    segment: List[str] = []

    def inspect(words: List[str]) -> None:
        while words and words[0] == "!":
            words = words[1:]
        while words and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0]):
            words = words[1:]
        if not words:
            return
        executable = words[0]
        if executable == "exec":
            words = words[1:]
            if words and words[0] == "-a":
                words = words[2:]
            if not words:
                return
            executable = words[0]
        if executable in builtins or executable.startswith("-"):
            return
        runners.append(executable)

    for token in tokens:
        if token in separators:
            inspect(segment)
            segment = []
        else:
            segment.append(token)
    inspect(segment)
    return runners

# Supported marker files for quality test runner auto-detection
_TEST_MARKERS: List[Tuple[str, str]] = [
    ("package.json", "npm test"),
    ("pyproject.toml", "pytest"),
    ("setup.py", "pytest"),
    ("setup.cfg", "pytest"),
    ("Cargo.toml", "cargo test"),
    ("Makefile", "make test"),
    ("go.mod", "go test ./..."),
]

# Path regex to extract candidate relative file/dir citations from text
_PATH_TOKEN_REGEX = re.compile(
    r'(?<![a-zA-Z0-9_\-\./])'
    r'([a-zA-Z0-9_\-]+/(?:[a-zA-Z0-9_\-\./]+)?|[a-zA-Z0-9_\-]+\.[a-zA-Z0-9]{1,5})'
    r'(?![a-zA-Z0-9_\-\./])'
)

# A token is only a citation when the author could not have meant prose. Criteria
# are written for a judge to read, and prose uses a slash for alternatives
# (authentication/authorization), ratios (909/1031) and short lists
# (dev/deploy/install). A warning about a file that was never meant to exist
# teaches the operator to skim the report, which is worse than no warning at
# all: an extensionless slash phrase cannot be told apart from a path with
# confidence, so it is left unreported (Fixes #313).
_FILE_EXTENSION_REGEX = re.compile(
    r'\.(?:md|py|json|ya?ml|toml|ts|tsx|js|jsx|rs|go|sh|txt|cfg|ini|css|html|sql|proto|lock)$',
    re.I,
)

# Punctuation a sentence glues to the end of a real citation; stripped before
# deciding whether the token is a file or a slash-terminated directory.
_TRAILING_PUNCTUATION = " \t\r\n.,;:)\"'`"

# Common non-path file-like words to ignore
_PATH_IGNORE_TOKENS = {
    "1.0.0", "0.1.0", "v1.0", "v2.0", "node:test", "node:assert",
    "http:", "https:", "git:", "file:", "true", "false", "null",
}


def _get_git_repo(
    project_root: Path, problems: Optional[List[str]] = None
) -> Optional[Repo]:
    """Return GitPython Repo instance if inside a git repository, else None.

    Not being inside a repository is the ordinary negative answer. A git
    failure that is NOT that answer (broken install, unreadable config,
    spawn failure) is recorded in *problems* and logged: "could not ask
    git" must never masquerade as "git says nothing is committed".
    """
    from snodo.tools.git import open_repo
    try:
        return open_repo(str(project_root))
    except (InvalidGitRepositoryError, NoSuchPathError):
        # Ordinary negative: this directory is not in a git repository.
        return None
    except Exception as e:
        _logger.debug(
            "Could not open git repository at %s: %s: %s",
            project_root, type(e).__name__, e,
        )
        if problems is not None:
            problems.append(
                f"could not open git repository at {project_root}: "
                f"{type(e).__name__}: {e}"
            )
        return None


def _is_path_committed(
    repo: Optional[Repo], rel_path: str, problems: Optional[List[str]] = None
) -> Optional[bool]:
    """Return True if rel_path (file or directory) has at least one committed file in HEAD.

    Returns None — not False — when the git check itself failed: the caller
    can still treat that falsy (the finding it emits is then caveated by the
    recorded problem), but a failure to ask is distinguishable from an
    answered "no".
    """
    if repo is None:
        return False
    try:
        if not repo.head.is_valid():
            return False
        norm = rel_path.rstrip("/\\")
        output = repo.git.ls_tree("-r", "--name-only", "HEAD", norm)
        return bool(output.strip())
    except Exception as e:
        reason = (
            f"git ls-tree for '{rel_path}' failed: {type(e).__name__}: {e}"
        )
        _logger.debug("Readiness git check failed: %s", reason)
        if problems is not None:
            problems.append(reason)
        return None


def _has_committed_markdown_files(
    repo: Optional[Repo], rel_dir: str, problems: Optional[List[str]] = None
) -> Optional[bool]:
    """Return True if rel_dir has at least one committed .md file in HEAD.

    None means the git check could not run (see ``_is_path_committed``).
    """
    if repo is None:
        return False
    try:
        if not repo.head.is_valid():
            return False
        norm = rel_dir.rstrip("/\\")
        output = repo.git.ls_tree("-r", "--name-only", "HEAD", norm)
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        return any(line.endswith(".md") for line in lines)
    except Exception as e:
        reason = (
            f"git ls-tree for '{rel_dir}' failed: {type(e).__name__}: {e}"
        )
        _logger.debug("Readiness git check failed: %s", reason)
        if problems is not None:
            problems.append(reason)
        return None


def _extract_cited_paths(text: str) -> List[str]:
    """Extract repository relative file and directory paths from criteria strings.

    Only tokens whose shape a sentence would not produce are citations: a named
    file with an extension (``docs/architecture.md``, ``README.md``) or a path
    explicitly marked as a directory with a trailing slash (``docs/decisions/``).
    The trailing slash is how criteria already distinguish a directory citation
    from prose — the shipped templates write ``docs/decisions/`` and never
    ``docs/decisions`` — so no new syntax is imposed on authors. A bare
    extensionless slash phrase (``authentication/authorization``,
    ``dev/deploy/install``) is prose and is not reported (Fixes #313).
    """
    paths: List[str] = []
    for match in _PATH_TOKEN_REGEX.finditer(text):
        raw = match.group(1)
        token = raw.strip()
        if token in _PATH_IGNORE_TOKENS or token.startswith((".", "/", "\\")):
            continue
        token = token.rstrip(_TRAILING_PUNCTUATION)
        if not token or token in _PATH_IGNORE_TOKENS:
            continue
        # A trailing slash survived punctuation stripping only if it was the
        # last character of the raw token; it marks a deliberate directory
        # citation rather than a slash the sentence happened to place.
        directory_citation = raw.rstrip(_TRAILING_PUNCTUATION).endswith("/")
        if _FILE_EXTENSION_REGEX.search(token) or directory_citation:
            paths.append(token)
    return paths


def _record_resolved_binary(
    findings: List[ReadinessFinding],
    mode_id: str,
    coder_name: str,
    binary_path: str,
    version_args: Tuple[str, ...] = ("--version",),
) -> str:
    """Report which install and version PATH resolution picked for a coder.

    A bare existence check (``shutil.which``) answers "is a binary named
    ``opencode`` on PATH" — not "which one". Two installs, the older earlier on
    PATH, are indistinguishable to it, and a long-running server that captured
    its PATH before an upgrade keeps dispatching to the stale one with nothing
    in the record saying so. This finding names the resolved path and the
    version that path reports, so the operator can see the mismatch between the
    binary they think runs and the one that does (Fixes #290).

    Reported as INFO: this is not a fault to fix, it is the provenance of the
    check that already passed. It is unscored, like every workstation finding.
    """
    from snodo.coders.availability import read_binary_version

    version = read_binary_version(binary_path, tuple(version_args))
    version_detail = f" version {version}" if version else " (version unknown)"
    findings.append(
        ReadinessFinding(
            id=f"coder_binary_resolved:{coder_name}",
            kind=ReadinessKind.WORKSTATION,
            severity=FindingSeverity.INFO,
            modes=[mode_id],
            description=(
                f"{coder_name} for mode '{mode_id}' resolves to "
                f"'{binary_path}'{version_detail}."
            ),
            remediation=(
                "If this is not the build you expect, PATH order — not the "
                f"coder configuration — decides which '{coder_name}' runs; "
                "put the intended install first on PATH."
            ),
            fix_cost=1,
        )
    )
    return version


def _check_opencode_cli_contract(
    findings: List[ReadinessFinding], mode_id: str, binary_path: str, version: str,
) -> None:
    """Best-effort check that the installed OpenCode CLI accepts adapter flags."""
    from snodo.coders.opencode_cli_adapter import OPENCODE_CLI_ADAPTERS

    match = re.search(r"(\d+)\.\d+", version)
    major = int(match.group(1)) if match else None
    supported = ", ".join(str(item) for item in OPENCODE_CLI_ADAPTERS)
    if major not in OPENCODE_CLI_ADAPTERS:
        findings.append(ReadinessFinding(
            id="opencode_cli_unsupported_major", kind=ReadinessKind.WORKSTATION,
            severity=FindingSeverity.WARN, modes=[mode_id],
            description=f"OpenCode CLI version {version or 'unknown'} has no snodo adapter; supported majors: {supported}.",
            remediation="Install an OpenCode CLI major supported by snodo.", fix_cost=2,
        ))
        return

    from snodo.coders.availability import read_binary_output

    help_text = read_binary_output(binary_path, ("run", "--help"))
    if not help_text:
        return
    flags = [arg for arg in OPENCODE_CLI_ADAPTERS[major].build_launch_argv("PROMPT", "PROJECT", "") if arg.startswith("--")]
    for flag in flags:
        if flag not in help_text:
            findings.append(ReadinessFinding(
                id=f"opencode_cli_missing_flag:{flag}", kind=ReadinessKind.WORKSTATION,
                severity=FindingSeverity.WARN, modes=[mode_id],
                description=f"OpenCode CLI version {version} does not list {flag} in 'opencode run --help', but snodo sends it.",
                remediation="Install a compatible OpenCode CLI version.", fix_cost=2,
            ))


def _resolve_model_provider_env(model_name: str) -> Optional[Tuple[str, str]]:
    """Return (env_var_name, provider_name) for a given model string, or None."""
    if not model_name:
        return None
    m = model_name.lower()
    if m.startswith(("claude", "anthropic")):
        return ("ANTHROPIC_API_KEY", "Anthropic")
    if m.startswith(("gpt", "o1", "o3", "openai")):
        return ("OPENAI_API_KEY", "OpenAI")
    if m.startswith(("gemini", "google")):
        return ("GEMINI_API_KEY", "Google Gemini")
    if m.startswith("deepseek"):
        return ("DEEPSEEK_API_KEY", "DeepSeek")
    if m.startswith("openrouter"):
        return ("OPENROUTER_API_KEY", "OpenRouter")
    return None


def _check_model_readiness(model: str, modes: List[str], findings: List[ReadinessFinding]) -> None:
    """Resolve model/provider and credential through the same config path as runs."""
    from snodo.config import ConfigManager

    manager = ConfigManager()
    provider = ConfigManager.provider_for_model(model)
    if not provider:
        findings.append(ReadinessFinding(
            id=f"credential_missing:model:{model}", kind=ReadinessKind.WORKSTATION,
            severity=FindingSeverity.WARN, modes=modes,
            description=f"Model '{model}' does not resolve to a known provider.",
            remediation="Configure a model identifier and provider supported by Snodo.", fix_cost=2,
        ))
        return
    try:
        pc = manager.get_providers().get(provider)
        if manager.provider_uses_oauth(provider):
            from snodo.infrastructure.chatgpt_oauth import chatgpt_sign_in_state

            if not chatgpt_sign_in_state():
                findings.append(ReadinessFinding(
                    id=f"credential_missing:{provider}", kind=ReadinessKind.WORKSTATION,
                    severity=FindingSeverity.WARN, modes=modes,
                    description=f"Provider '{provider}' is not signed in for model '{model}'.",
                    remediation=f"Sign in with 'snodo models --provider {provider} --authenticate'.",
                    fix_cost=3,
                ))
            return
        if pc and pc.api_key_ref and pc.api_key_ref.strip().startswith("command:"):
            findings.append(ReadinessFinding(
                id=f"credential_missing:{provider}", kind=ReadinessKind.WORKSTATION,
                severity=FindingSeverity.INFO, modes=modes,
                description=f"Credential reference for provider '{provider}' uses a command and cannot be checked offline.",
                remediation="Verify the credential reference with 'snodo config test'.", fix_cost=1,
            ))
            return
        key = ConfigManager.resolve_provider_key(provider, pc)
    except Exception as exc:
        findings.append(ReadinessFinding(
            id=f"credential_missing:{provider}", kind=ReadinessKind.WORKSTATION,
            severity=FindingSeverity.WARN, modes=modes,
            description=f"Credential configuration for provider '{provider}' could not be resolved ({type(exc).__name__}).",
            remediation="Correct the credential reference or encrypted key file.", fix_cost=2,
        ))
        return
    if not key:
        env = _resolve_model_provider_env(model)
        env_var = env[0] if env else (manager.get_providers().get(provider).api_key_env if manager.get_providers().get(provider) else "")
        findings.append(ReadinessFinding(
            id=f"credential_missing:{env_var or provider}", kind=ReadinessKind.WORKSTATION,
            severity=FindingSeverity.WARN, modes=modes,
            description=f"No credential is configured for provider '{provider}' used by model '{model}'"
            + (f" (expected {env_var})." if env_var else "."),
            remediation=(f"Configure credentials for '{provider}' with 'snodo config add'" + (f" or export {env_var}." if env_var else ".")), fix_cost=3,
        ))


def assess_readiness(
    project_root: Path,
    protocol: Protocol,
    protocol_errors: Optional[List[str]] = None,
) -> ReadinessAssessment:
    """Assess method scaffolding readiness of project_root relative to protocol.

    Derives all checks dynamically from the compiled protocol.
    Returns a ReadinessAssessment containing the scored repository figure and
    ordered findings (cheapest fix at highest severity first).
    """
    # Git checks that could not run are collected here so the assessment can
    # surface "a tool failure, not a verdict" to the operator instead of
    # letting falsy fallbacks read as confident "not committed" answers.
    git_problems: List[str] = []
    repo = _get_git_repo(project_root, git_problems)
    all_mode_ids = [m.mode_id for m in protocol.modes]
    repository_findings: List[ReadinessFinding] = []
    workstation_findings: List[ReadinessFinding] = []
    total_repo_checks = 0

    # Use the canonical protocol verifier rather than duplicating well-formedness rules.
    from snodo.compiler.verifier import verify_protocol

    verification = verify_protocol(protocol)
    well_formedness_errors = protocol_errors if protocol_errors is not None else verification.errors
    if well_formedness_errors:
        total_repo_checks += 1
        repository_findings.append(ReadinessFinding(
            id="protocol_well_formedness",
            kind=ReadinessKind.REPOSITORY,
            severity=FindingSeverity.BLOCKER,
            modes=all_mode_ids,
            description="Protocol is not well-formed: " + "; ".join(well_formedness_errors),
            remediation="Correct the protocol errors and run 'snodo protocol validate' again.",
            fix_cost=2,
        ))

    # Run isolation requires an existing commit; delivery modes also need a
    # configured remote. These checks are local-only and never contact a host.
    if repo is not None:
        total_repo_checks += 1
        try:
            if not repo.head.is_valid():
                repository_findings.append(ReadinessFinding(
                    id="git_unborn_head", kind=ReadinessKind.REPOSITORY,
                    severity=FindingSeverity.BLOCKER, modes=all_mode_ids,
                    description="Git HEAD has no commit; isolated task worktrees cannot be created.",
                    remediation="Create and commit an initial repository commit before running governed tasks.", fix_cost=2,
                ))
        except Exception as exc:
            git_problems.append(f"could not inspect git HEAD: {type(exc).__name__}: {exc}")

    delivery_modes = [mode for mode in protocol.modes if protocol.delivery_for(mode.mode_id) in {"push_branch", "change_request"}]
    needs_remote = bool(delivery_modes)
    if needs_remote and repo is not None:
        total_repo_checks += 1
        remote_name = getattr(protocol.execution, "delivery_remote", "origin") or "origin"
        try:
            remote = repo.remote(remote_name)
            remote_url = next(iter(remote.urls), "")
            if not remote_url:
                raise ValueError("remote has no URL")
        except Exception as exc:
            from git.exc import GitCommandError
            if isinstance(exc, GitCommandError):
                git_problems.append(f"could not inspect git remote '{remote_name}': {type(exc).__name__}")
                remote = None
            else:
                remote = False
        if remote is False:
            repository_findings.append(ReadinessFinding(
                id="delivery_remote_missing", kind=ReadinessKind.REPOSITORY,
                severity=FindingSeverity.BLOCKER, modes=[mode.mode_id for mode in delivery_modes],
                description=f"Delivery requires git remote '{remote_name}', which is not configured.",
                remediation=f"Configure git remote '{remote_name}' with the repository's delivery URL.", fix_cost=2,
            ))

    # Map each validator to the modes that activate it
    validator_modes: Dict[str, List[str]] = {}
    for mode in protocol.modes:
        for v_id in mode.validators:
            validator_modes.setdefault(v_id, []).append(mode.mode_id)

    for val in protocol.validators:
        if val.validator_id not in validator_modes:
            validator_modes[val.validator_id] = all_mode_ids

    # ──────────────────────────────────────────────────────────────────────────
    # Check 1: Protocol file committed in git
    # ──────────────────────────────────────────────────────────────────────────
    total_repo_checks += 1
    protocol_rel = ".snodo/protocol.yml"
    protocol_on_disk = (project_root / protocol_rel).exists()
    protocol_committed = _is_path_committed(repo, protocol_rel, git_problems)

    if not protocol_committed:
        if protocol_on_disk:
            repository_findings.append(
                ReadinessFinding(
                    id="protocol_uncommitted",
                    kind=ReadinessKind.REPOSITORY,
                    severity=FindingSeverity.WARN,
                    modes=all_mode_ids,
                    description=f"Protocol file '{protocol_rel}' exists in working tree but is uncommitted in git HEAD.",
                    remediation=f"git add {protocol_rel} && git commit -m 'chore: commit protocol'",
                    fix_cost=1,
                )
            )
        else:
            repository_findings.append(
                ReadinessFinding(
                    id="protocol_missing",
                    kind=ReadinessKind.REPOSITORY,
                    severity=FindingSeverity.BLOCKER,
                    modes=all_mode_ids,
                    description=f"Protocol file '{protocol_rel}' does not exist.",
                    remediation="Run 'snodo init' to generate a protocol file",
                    fix_cost=2,
                )
            )

    # ──────────────────────────────────────────────────────────────────────────
    # Check 2: Architecture Validator / Decision Records
    # ──────────────────────────────────────────────────────────────────────────
    architecture_validators = [
        v for v in protocol.validators
        if v.validator_type == "architecture" or any(
            "decision" in c.lower() or "adr" in c.lower() for c in v.criteria
        )
    ]

    for val in architecture_validators:
        total_repo_checks += 1
        modes = validator_modes.get(val.validator_id, all_mode_ids)
        decision_paths = _detect_decision_paths(project_root)
        committed_decision_path = next(
            (
                path for path in decision_paths
                if _has_committed_markdown_files(repo, path, git_problems)
            ),
            None,
        )

        if committed_decision_path is None:
            if decision_paths:
                decision_path = decision_paths[0]
                repository_findings.append(
                    ReadinessFinding(
                        id=f"architecture_decisions_uncommitted:{val.validator_id}",
                        kind=ReadinessKind.REPOSITORY,
                        severity=FindingSeverity.BLOCKER,
                        modes=modes,
                        description=(
                            f"Validator '{val.validator_id}' ({val.validator_type}) requires recorded decisions. "
                            f"Decision record(s) exist in '{decision_path}/' on disk but are uncommitted in git HEAD; "
                            "task worktrees will not see them."
                        ),
                        remediation=f"git add {decision_path}/*.md && git commit -m 'docs: commit decision records'",
                        fix_cost=1,
                    )
                )
            else:
                repository_findings.append(
                    ReadinessFinding(
                        id=f"architecture_decisions_missing:{val.validator_id}",
                        kind=ReadinessKind.REPOSITORY,
                        severity=FindingSeverity.BLOCKER,
                        modes=modes,
                        description=(
                            f"Validator '{val.validator_id}' ({val.validator_type}) requires recorded decisions, "
                            "but no decision records exist in the conventional decision-record locations."
                        ),
                        remediation="Create a conventional decision-record directory and commit initial decision records (e.g. docs/decisions/001-init.md)",
                        fix_cost=2,
                    )
                )

    # ──────────────────────────────────────────────────────────────────────────
    # Check 3: Quality Validator / Test Command Resolution
    # ──────────────────────────────────────────────────────────────────────────
    quality_validators = [v for v in protocol.validators if v.validator_type == "quality"]

    for val in quality_validators:
        total_repo_checks += 1
        modes = validator_modes.get(val.validator_id, all_mode_ids)
        tooling_cmd = val.tooling.get("test_command") if val.tooling else None

        # Check for committed marker files
        detected_marker_cmd = None
        detected_marker_file = None
        uncommitted_marker_file = None

        for marker_file, default_cmd in _TEST_MARKERS:
            if _is_path_committed(repo, marker_file, git_problems):
                detected_marker_cmd = default_cmd
                detected_marker_file = marker_file
                break
            elif (project_root / marker_file).exists():
                uncommitted_marker_file = marker_file
                detected_marker_cmd = default_cmd

        effective_cmd = tooling_cmd or detected_marker_cmd

        if tooling_cmd:
            pass  # Explicit test_command in protocol satisfies tree readiness
        elif detected_marker_file:
            pass  # Committed marker file satisfies tree readiness
        elif uncommitted_marker_file:
            repository_findings.append(
                ReadinessFinding(
                    id=f"quality_marker_uncommitted:{val.validator_id}",
                    kind=ReadinessKind.REPOSITORY,
                    severity=FindingSeverity.BLOCKER,
                    modes=modes,
                    description=(
                        f"Quality validator '{val.validator_id}' has no tooling.test_command "
                        f"and marker file '{uncommitted_marker_file}' is uncommitted in git HEAD."
                    ),
                    remediation=f"git add {uncommitted_marker_file} && git commit or configure tooling.test_command in protocol.yml",
                    fix_cost=1,
                )
            )
        else:
            repository_findings.append(
                ReadinessFinding(
                    id=f"quality_test_command_unresolvable:{val.validator_id}",
                    kind=ReadinessKind.REPOSITORY,
                    severity=FindingSeverity.BLOCKER,
                    modes=modes,
                    description=(
                        f"Quality validator '{val.validator_id}' cannot resolve a test command: "
                        "no tooling.test_command configured and no test marker file detected in git tree."
                    ),
                    remediation="Set tooling.test_command in protocol.yml (e.g. test_command: 'pytest') or commit a project marker file",
                    fix_cost=2,
                )
            )

        # Workstation Check: is the runner executable on PATH?
        if effective_cmd:
            for runner_binary in _test_command_runners(effective_cmd):
                if shutil.which(runner_binary):
                    continue
                workstation_findings.append(
                    ReadinessFinding(
                        id=f"quality_runner_missing_on_path:{runner_binary}",
                        kind=ReadinessKind.WORKSTATION,
                        severity=FindingSeverity.WARN,
                        modes=modes,
                        description=(
                            f"Test runner binary '{runner_binary}' for validator '{val.validator_id}' "
                            "is not found on workstation PATH."
                        ),
                        remediation=f"Install '{runner_binary}' or ensure it is available on PATH",
                        fix_cost=3,
                    )
                )

    # ──────────────────────────────────────────────────────────────────────────
    # Check 4: Paths Cited in Criteria and Constraints
    # ──────────────────────────────────────────────────────────────────────────
    seen_cited_paths: Set[str] = set()
    for val in protocol.validators:
        modes = validator_modes.get(val.validator_id, all_mode_ids)
        combined_text = " ".join(val.criteria) + " " + " ".join(
            c.description + " " + c.expression for c in val.constraints
        )
        for cited_path in _extract_cited_paths(combined_text):
            # Exclude docs/decisions (handled by architecture check) and protocol
            if cited_path.startswith("docs/decisions") or cited_path == ".snodo/protocol.yml":
                continue
            if cited_path in seen_cited_paths:
                continue
            seen_cited_paths.add(cited_path)

            total_repo_checks += 1
            if _is_path_committed(repo, cited_path, git_problems):
                continue
            elif (project_root / cited_path).exists():
                repository_findings.append(
                    ReadinessFinding(
                        id=f"cited_path_uncommitted:{cited_path}",
                        kind=ReadinessKind.REPOSITORY,
                        severity=FindingSeverity.WARN,
                        modes=modes,
                        description=(
                            f"Path '{cited_path}' cited in criteria of validator '{val.validator_id}' "
                            "exists on disk but is uncommitted in git HEAD."
                        ),
                        remediation=f"git add {cited_path} && git commit",
                        fix_cost=1,
                    )
                )
            else:
                repository_findings.append(
                    ReadinessFinding(
                        id=f"cited_path_missing:{cited_path}",
                        kind=ReadinessKind.REPOSITORY,
                        severity=FindingSeverity.WARN,
                        modes=modes,
                        description=(
                            f"Path '{cited_path}' cited in criteria of validator '{val.validator_id}' "
                            "does not exist in repository."
                        ),
                        remediation=f"Create and commit '{cited_path}'",
                        fix_cost=2,
                    )
                )

    # ──────────────────────────────────────────────────────────────────────────
    # Check 5: Coder Configuration & Binaries & Credentials
    # ──────────────────────────────────────────────────────────────────────────
    checked_models: Set[str] = set()

    for mode in protocol.modes:
        coder_name = (mode.coder or "").lower()
        mode_id = mode.mode_id

        # Tree checks for coder configs
        if coder_name == "agy":
            for agy_cfg in [".agy", ".gemini"]:
                if (project_root / agy_cfg).exists():
                    total_repo_checks += 1
                    if not _is_path_committed(repo, agy_cfg, git_problems):
                        repository_findings.append(
                            ReadinessFinding(
                                id=f"coder_config_uncommitted:{coder_name}",
                                kind=ReadinessKind.REPOSITORY,
                                severity=FindingSeverity.WARN,
                                modes=[mode_id],
                                description=f"Coder configuration '{agy_cfg}' for agy exists on disk but is uncommitted in git HEAD.",
                                remediation=f"git add {agy_cfg} && git commit",
                                fix_cost=1,
                            )
                        )
            # Workstation check for agy binary: name WHICH one, not just that
            # some 'agy' exists. An upgrade that leaves an older install
            # earlier on PATH is invisible to a bare existence check, and the
            # operator chases a bug an uninstalled binary is causing (Fixes #290).
            agy_path = shutil.which("agy")
            if not agy_path:
                workstation_findings.append(
                    ReadinessFinding(
                        id="coder_binary_missing:agy",
                        kind=ReadinessKind.WORKSTATION,
                        severity=FindingSeverity.WARN,
                        modes=[mode_id],
                        description=f"Antigravity CLI ('agy') configured for mode '{mode_id}' is not found on PATH.",
                        remediation="Install agy: https://antigravity.google/docs/cli",
                        fix_cost=3,
                    )
                )
            else:
                _record_resolved_binary(
                    workstation_findings, mode_id, "agy", agy_path,
                )

        elif coder_name == "opencode-cli":
            for opencode_cfg in ["opencode.json", "opencode.toml"]:
                if (project_root / opencode_cfg).exists():
                    total_repo_checks += 1
                    if not _is_path_committed(repo, opencode_cfg, git_problems):
                        repository_findings.append(
                            ReadinessFinding(
                                id=f"coder_config_uncommitted:{coder_name}",
                                kind=ReadinessKind.REPOSITORY,
                                severity=FindingSeverity.WARN,
                                modes=[mode_id],
                                description=f"Coder configuration '{opencode_cfg}' for opencode-cli exists on disk but is uncommitted in git HEAD.",
                                remediation=f"git add {opencode_cfg} && git commit",
                                fix_cost=1,
                            )
                        )
            opencode_path = shutil.which("opencode")
            if not opencode_path:
                workstation_findings.append(
                    ReadinessFinding(
                        id="coder_binary_missing:opencode",
                        kind=ReadinessKind.WORKSTATION,
                        severity=FindingSeverity.WARN,
                        modes=[mode_id],
                        description=f"OpenCode CLI ('opencode') configured for mode '{mode_id}' is not found on PATH.",
                        remediation="Install opencode: curl -fsSL https://opencode.ai/install | bash",
                        fix_cost=3,
                    )
                )
            else:
                # Which install, and what version: the operator whose coder runs
                # an already-uninstalled opencode needs THIS line to see it
                # (Fixes #290).
                version = _record_resolved_binary(
                    workstation_findings, mode_id, "opencode", opencode_path,
                    version_args=("--version",),
                )
                _check_opencode_cli_contract(workstation_findings, mode_id, opencode_path, version)

        elif coder_name == "opencode":
            if not shutil.which("docker"):
                workstation_findings.append(
                    ReadinessFinding(
                        id="coder_binary_missing:docker",
                        kind=ReadinessKind.WORKSTATION,
                        severity=FindingSeverity.WARN,
                        modes=[mode_id],
                        description=f"Docker required for opencode container coder in mode '{mode_id}' is not found on PATH.",
                        remediation="Install and start Docker",
                        fix_cost=3,
                    )
                )

        # Model credential checks (workstation, unscored)
        model_str = mode.coder_config.get("model") if mode.coder_config else None
        if model_str and model_str not in checked_models:
            checked_models.add(model_str)
            _check_model_readiness(model_str, [mode_id], workstation_findings)

    # Check validator models
    for val in protocol.validators:
        if val.model and val.model not in checked_models:
            checked_models.add(val.model)
            _check_model_readiness(val.model, validator_modes.get(val.validator_id, all_mode_ids), workstation_findings)

    # Check for plaintext keys configured in config.yml (workstation, unscored)
    try:
        from snodo.config import ConfigManager, DEFAULT_PROVIDER_CATALOG
        cfg_mgr = ConfigManager()
        raw_config = cfg_mgr.load()
        raw_providers = raw_config.get("providers", {})
        plaintext_providers = []
        if isinstance(raw_providers, dict):
            for prov_name, prov_data in sorted(raw_providers.items()):
                if isinstance(prov_data, dict):
                    plaintext_key = str(prov_data.get("api_key") or "").strip()
                    env_var = str(prov_data.get("api_key_env") or "").strip()
                    if not env_var:
                        default_pc = DEFAULT_PROVIDER_CATALOG.get(prov_name)
                        if default_pc and default_pc.api_key_env:
                            env_var = default_pc.api_key_env
                    if plaintext_key and not plaintext_key.startswith("@keys/"):
                        plaintext_providers.append((prov_name, env_var))
        raw_credentials = raw_config.get("credentials", {})
        plaintext_credentials = []
        if isinstance(raw_credentials, dict):
            for name, data in sorted(raw_credentials.items()):
                if isinstance(data, dict):
                    key = str(data.get("api_key") or "").strip()
                    if key and not key.startswith("@keys/"):
                        plaintext_credentials.append(name)
        if plaintext_providers or plaintext_credentials:
            names = ", ".join(f"'{name}'" for name, _ in plaintext_providers)
            envs = ", ".join(env for _, env in plaintext_providers if env)
            subject = f"provider {names}" if len(plaintext_providers) == 1 else f"providers {names}"
            description = (
                f"Plaintext API key configured for {subject} in config.yml"
                + (f" while environment variable(s) {envs} are available." if envs else ".")
                if plaintext_providers else ""
            )
            if plaintext_credentials:
                credential_names = ", ".join(f"'{name}'" for name in plaintext_credentials)
                credential_subject = "credential" if len(plaintext_credentials) == 1 else "credentials"
                description += (" " if description else "") + (
                    f"Plaintext API key configured for {credential_subject} {credential_names} in config.yml."
                )
            remediation = "Run snodo config --encrypt-provider-keys"
            if plaintext_providers:
                remediation += ", or remove 'api_key' from config.yml " + (
                    f"and export {envs} for the affected providers." if envs else "and use environment variables."
                )
            else:
                remediation += "."
            workstation_findings.append(
                ReadinessFinding(
                    id="plaintext_key_configured",
                    kind=ReadinessKind.WORKSTATION,
                    severity=FindingSeverity.WARN,
                    modes=all_mode_ids,
                    description=description,
                    remediation=remediation,
                    fix_cost=1,
                )
            )
    except Exception as e:
        _logger.debug("Failed checking config.yml for plaintext keys: %s", e)

    # ──────────────────────────────────────────────────────────────────────────
    # Check 6: Execution Prepare Command (Workstation)
    # ──────────────────────────────────────────────────────────────────────────
    prepare_cmd = getattr(protocol.execution, "prepare_command", None)
    if prepare_cmd:
        prep_binary = prepare_cmd.strip().split()[0]
        if not shutil.which(prep_binary):
            workstation_findings.append(
                ReadinessFinding(
                    id=f"prepare_command_binary_missing:{prep_binary}",
                    kind=ReadinessKind.WORKSTATION,
                    severity=FindingSeverity.WARN,
                    modes=all_mode_ids,
                    description=f"Execution prepare_command binary '{prep_binary}' is not found on workstation PATH.",
                    remediation=f"Install '{prep_binary}' or add it to PATH",
                    fix_cost=3,
                )
            )

    # ──────────────────────────────────────────────────────────────────────────
    # Git tool failures: a check that could not run is not a verdict
    # ──────────────────────────────────────────────────────────────────────────
    # Any "uncommitted"/"missing" finding produced while git probes were
    # failing is suspect: the negative answer came from the probe breaking,
    # not from git. Surface the collected reasons so a broken git install is
    # reported as a tool failure rather than as scaffold findings about the
    # project.
    if git_problems:
        # A failed probe is a check that did not pass, so it counts against
        # the score like any other finding rather than shrinking the score
        # by a finding with no check behind it.
        total_repo_checks += 1
        unique_problems = list(dict.fromkeys(git_problems))
        repository_findings.append(
            ReadinessFinding(
                id="git_check_unavailable",
                kind=ReadinessKind.REPOSITORY,
                severity=FindingSeverity.WARN,
                modes=all_mode_ids,
                description=(
                    "git could not be queried while assessing readiness; the "
                    "'uncommitted'/'missing' findings above may be wrong. "
                    "Reasons: " + "; ".join(unique_problems)
                ),
                remediation="Fix the git installation or repository, then re-run 'snodo ready'",
                fix_cost=2,
            )
        )

    # ──────────────────────────────────────────────────────────────────────────
    # Score calculation (Repository Scaffolding only)
    # ──────────────────────────────────────────────────────────────────────────
    passed_repo_checks = max(0, total_repo_checks - len(repository_findings))
    if total_repo_checks > 0:
        score = round((passed_repo_checks / total_repo_checks) * 100)
    else:
        score = 100

    return ReadinessAssessment(
        protocol_id=protocol.protocol_id,
        score=score,
        total_checks=total_repo_checks,
        passed_checks=passed_repo_checks,
        repository_findings=repository_findings,
        workstation_findings=workstation_findings,
    )
