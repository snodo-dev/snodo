#!/usr/bin/env python3
"""Print tests affected by the diff from a base commit to HEAD."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

RUNTIME_READ_TESTS = {
    "packages/snodo-guard/": {
        "tests": ("tests/guard/test_guard_js_package.py",),
    },
    "packages/snodo-dispatch-core/": {
        "tests": ("tests/web/test_dispatch_core.py",),
    },
    "docs/decisions/": {
        "tests": ("tests/test_decision_rules_file.py",),
    },
    "docs/": {
        "tests": (
            "tests/mcp/test_server.py",
            "tests/mcp/test_structure_guidance.py",
            "tests/mcp/test_blocked_plan_guidance.py",
        ),
    },
    "snodo/cli/commands/model_benchmark_prompt.txt": {
        "tests": ("tests/cli/test_models_benchmark.py",),
    },
    "schemas/protocol-v1.json": {
        "tests": ("tests/scripts/test_protocol_schema_publication.py",),
    },
    "packages/snodo-foundation/src/snodo/protocols/templates/": {
        "reference": re.compile(
            r"snodo\.protocols|PROTOCOL_TEMPLATES|list_templates|template_protocol|"
            r"TEMPLATES_DIR|_TEMPLATES_DIR|_load_protocol|verify_golden|"
            r"DEFAULT_PROTOCOL|SOLO_PROTOCOL|INTENT_PROTOCOL|load_protocol|"
            r"protocols?[/\\]templates?"
        ),
    },
}
GUIDE_MARKER = re.compile(r"<!--\s*snodo-guide\s+.+?-->")

SHARED_FILES = {
    "pyproject.toml",
    "uv.lock",
    "tests/conftest.py",
    "tests/strategies.py",
    "Makefile",
    "scripts/gate_remote.sh",
    ".snodo/protocol.yml",
}

# Scripts that are part of the gate itself. A change to one of them can change
# every gate check, so they keep the whole-suite fallback.
GATE_SCRIPTS = {
    "scripts/enforce_file_length.py",
    "scripts/enforce_docs_coverage.py",
    "scripts/enforce_vocabularies.py",
    "scripts/enforce_changelog.py",
    "scripts/enforce_release_package_docs.py",
    "scripts/enforce_cloud_schema.py",
    "scripts/enforce_audit_event_contract.py",
    "scripts/select_affected_tests.py",
}


def _run_git(*args: str) -> str:
    return subprocess.check_output(  # noqa: S603 - git is the fixed executable
        ["git", *args], text=True, stderr=subprocess.PIPE  # noqa: S607
    ).strip()


def module_name(path: str) -> str | None:
    """Map a first-party Python source path to its importable dotted module."""
    parts = Path(path).with_suffix("").parts
    if "src" in parts:
        src_index = parts.index("src")
        if parts[src_index + 1 : src_index + 2] != ("snodo",):
            return None
        parts = parts[src_index + 1 :]
    elif parts and parts[0] == "snodo":
        pass
    else:
        return None
    if not parts or parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else None


def test_references_module(source: str, module: str) -> bool:
    """Whether Python test source imports the given dotted module."""
    escaped = re.escape(module)
    # import a.b.c (including a comma-separated import list)
    if re.search(rf"(?m)^\s*import\s+[^\n#]*\b{escaped}\b", source):
        return True
    parent, _, leaf = module.rpartition(".")
    if parent and re.search(
        rf"(?m)^\s*from\s+{re.escape(parent)}\s+import\s+[^\n#]*\b{re.escape(leaf)}\b",
        source,
    ):
        return True
    # from a.b.c import ... is also an import of the module itself
    return bool(re.search(rf"(?m)^\s*from\s+{escaped}\s+import\b", source))


def is_test_module(path: Path) -> bool:
    """Whether a Python file is a pytest test module rather than a helper."""
    return path.name.startswith("test_") or path.name.endswith("_test.py")


def helper_is_imported(source: str, helper: Path) -> bool:
    """Whether a test module imports a helper by its module name."""
    name = re.escape(helper.stem)
    return bool(
        re.search(
            rf"(?m)^\s*(?:from\s+[.\w]*\b{name}\s+import\b|import\s+[.\w]*\b{name}\b)",
            source,
        )
    )


def select(repo: Path, base: str) -> list[str]:
    """Return sorted test paths affected by ``base..HEAD``."""
    _run_git("rev-parse", "--verify", f"{base}^{{commit}}")
    names = _run_git("diff", "--name-only", "--no-renames", base, "HEAD")
    changed = [name for name in names.splitlines() if name]
    # Dependency metadata and standalone test/build tools can affect any test.
    if any(
        name in SHARED_FILES
        or name in GATE_SCRIPTS
        or (name.startswith("packages/") and name.endswith("/pyproject.toml"))
        for name in changed
    ):
        return ["tests/"]

    selected: set[str] = set()
    modules: set[str] = set()
    changed_scripts: set[str] = set()
    matched_helpers: set[Path] = set()
    for name in changed:
        if name.startswith("tests/golden/snapshots/"):
            if name.endswith(".golden.json"):
                snapshot_test = repo / "tests/golden/test_template_snapshots.py"
                if snapshot_test.is_file():
                    selected.add(snapshot_test.relative_to(repo).as_posix())
                else:
                    selected.add("tests/golden/")
            else:
                selected.add("tests/golden/")
            continue
        for prefix, rule in RUNTIME_READ_TESTS.items():
            if not name.startswith(prefix):
                continue
            if prefix == "docs/":
                texts = []
                for ref in ("HEAD", base):
                    try:
                        texts.append(_run_git("show", f"{ref}:{name}"))
                    except subprocess.CalledProcessError:
                        pass
                if not any(GUIDE_MARKER.search(text) for text in texts):
                    break
            if "tests" in rule:
                selected.update(
                    test for test in rule["tests"] if (repo / test).is_file()
                )
            else:
                pattern = rule["reference"]
                for path in sorted((repo / "tests").rglob("*.py")):
                    try:
                        source = path.read_text(encoding="utf-8")
                    except (OSError, UnicodeError):
                        continue
                    if pattern.search(source):
                        selected.add(path.relative_to(repo).as_posix())
            break
        if name.startswith("tests/") and Path(name).name == "conftest.py":
            directory = (repo / name).parent
            for path in sorted(directory.rglob("*.py")):
                if (
                    path.is_file()
                    and is_test_module(path)
                ):
                    selected.add(path.relative_to(repo).as_posix())
        elif name.startswith("tests/") and name.endswith(".py"):
            if (repo / name).is_file():
                selected.add(name)
        elif name.startswith("scripts/") and name.endswith(".py"):
            changed_scripts.add(Path(name).name)
        elif name.endswith(".py"):
            module = module_name(name)
            if module:
                modules.add(module)

    if changed_scripts:
        named: set[str] = set()
        for path in sorted((repo / "tests").rglob("*.py")):
            if not path.is_file():
                continue
            try:
                source = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            for script in changed_scripts:
                if script not in source:
                    continue
                if is_test_module(path):
                    selected.add(path.relative_to(repo).as_posix())
                    named.add(script)
                else:
                    matched_helpers.add(path)
        for script in changed_scripts:
            if script not in named:
                selected.add("tests/scripts/")

    if modules:
        for path in sorted((repo / "tests").rglob("*.py")):
            try:
                source = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            if any(test_references_module(source, module) for module in modules):
                if is_test_module(path):
                    selected.add(path.relative_to(repo).as_posix())
                else:
                    matched_helpers.add(path)
    if matched_helpers:
        for path in sorted((repo / "tests").rglob("*.py")):
            if not path.is_file() or not is_test_module(path):
                continue
            try:
                source = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                continue
            if any(helper_is_imported(source, helper) for helper in matched_helpers):
                selected.add(path.relative_to(repo).as_posix())
    return sorted(selected)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Select tests affected by changes from a base commit to HEAD."
    )
    parser.add_argument("--base", required=True, help="Base commit or ref to compare.")
    args = parser.parse_args(argv)
    try:
        for path in select(Path.cwd(), args.base):
            print(path)
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.strip() if exc.stderr else str(exc)
        print(f"select_affected_tests: invalid or unavailable base {args.base!r}: {detail}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
