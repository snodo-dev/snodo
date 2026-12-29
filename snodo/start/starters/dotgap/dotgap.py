#!/usr/bin/env python3
"""Report variables that differ between .env and .env.example."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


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


def parse_line(line: str) -> tuple[str, str] | None:
    """Return (name, value) for a variable line, or None to skip the line."""
    text = line.strip()
    if not text or text.startswith("#"):
        return None
    if text.startswith(("export ", "export\t")):
        text = text[len("export"):].lstrip()
    if "=" not in text:
        return None
    name, raw_value = text.split("=", 1)
    name = name.strip()
    if not name:
        return None
    return name, parse_value(raw_value)


def read_env(path: Path) -> dict[str, tuple[int, str]]:
    """Return name -> (line number, value) for the variables in a file."""
    variables: dict[str, tuple[int, str]] = {}
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        parsed = parse_line(line)
        if parsed is not None:
            name, value = parsed
            variables[name] = (line_number, value)
    return variables


def compare(
    env: dict[str, tuple[int, str]],
    example: dict[str, tuple[int, str]],
    env_name: str,
    example_name: str,
) -> list[str]:
    """Return report lines for missing, empty and .env-only variables."""
    lines: list[str] = []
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
        f"only in .env: {name} ({env_name}:{line})"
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
        env = read_env(Path(args.env))
        example = read_env(Path(args.example))
    except (OSError, UnicodeDecodeError) as exc:
        print(f"dotgap: cannot read file: {exc}", file=sys.stderr)
        return 2
    report = compare(env, example, args.env, args.example)
    if not report:
        print("No gaps found.")
        return 0
    for line in report:
        print(line)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
