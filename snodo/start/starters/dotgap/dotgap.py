#!/usr/bin/env python3
"""Report variables that differ between .env and .env.example."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

NAME_RE = re.compile(r"^[A-Za-z_.-][A-Za-z0-9_.-]*$")


def parse_value(raw: str) -> str:
    """Return the value without surrounding spaces, quotes or inline comment."""
    value = raw.strip()
    if not value:
        return ""
    if value[0] in "\"'":
        quote = value[0]
        end = value.find(quote, 1)
        if end == -1:
            return value[1:]
        return value[1:end]
    for index, char in enumerate(value):
        if char == "#" and (index == 0 or value[index - 1].isspace()):
            return value[:index].rstrip()
    return value


def strip_prefix(line: str) -> str | None:
    """Return the assignment text, or None for blank lines and comments."""
    text = line.strip()
    if not text or text.startswith("#"):
        return None
    if text.startswith(("export ", "export\t")):
        text = text[len("export"):].lstrip()
    return text


def find_closing_quote(lines: list[str], start: int, quote: str) -> int | None:
    """Return the index of the line holding the closing quote, or None."""
    for index in range(start, len(lines)):
        if quote in lines[index]:
            return index
    return None


def read_env(path: Path, name: str) -> tuple[dict[str, tuple[int, str]], list[str]]:
    """Return name -> (line number, value) and reporting issues for a file."""
    variables: dict[str, tuple[int, str]] = {}
    issues: list[str] = []
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    index = 0
    while index < len(lines):
        line_number = index + 1
        text = strip_prefix(lines[index])
        index += 1
        if text is None or "=" not in text:
            continue
        var_name, raw_value = text.split("=", 1)
        var_name = var_name.strip()
        if not NAME_RE.match(var_name):
            issues.append(f"not a variable name ({name}:{line_number})")
            continue
        value = parse_value(raw_value)
        stripped = raw_value.strip()
        if stripped and stripped[0] in "\"'" and stripped.find(stripped[0], 1) == -1:
            quote = stripped[0]
            closing = find_closing_quote(lines, index, quote)
            if closing is None:
                issues.append(f"unclosed quote: {var_name} ({name}:{line_number})")
                break
            value = "\n".join([stripped] + lines[index:closing + 1])
            index = closing + 1
        variables[var_name] = (line_number, value)
    return variables, issues


def compare(
    env: dict[str, tuple[int, str]],
    example: dict[str, tuple[int, str]],
    env_name: str,
    example_name: str,
    issues: list[str],
) -> list[str]:
    """Return report lines for variables and parsing issues."""
    lines: list[str] = list(issues)
    lines.extend(
        f"missing: {name} ({example_name}:{line})"
        for name, (line, _) in example.items()
        if name not in env
    )
    lines.extend(
        f"empty: {name} ({env_name}:{line})"
        for name, (line, value) in env.items()
        if value == ""
    )
    lines.extend(
        f"only in {env_name}: {name} ({env_name}:{line})"
        for name, (line, _) in env.items()
        if name not in example
    )
    return lines


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser."""
    parser = argparse.ArgumentParser(
        description="Report what is missing from a .env file."
    )
    parser.add_argument("--env", default=".env", help="path to the env file")
    parser.add_argument(
        "--example", default=".env.example", help="path to the example file"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the command and return its exit status."""
    args = build_parser().parse_args(argv)
    try:
        env, env_issues = read_env(Path(args.env), args.env)
        example, example_issues = read_env(Path(args.example), args.example)
    except (OSError, UnicodeDecodeError) as exc:
        print(f"dotgap: cannot read file: {exc}", file=sys.stderr)
        return 2
    report = compare(
        env, example, args.env, args.example, env_issues + example_issues
    )
    if not report:
        print("No gaps found.")
        return 0
    for line in report:
        print(line)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
