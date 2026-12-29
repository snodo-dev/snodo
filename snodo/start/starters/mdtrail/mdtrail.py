#!/usr/bin/env python3
"""mdtrail: find dead links between Markdown files without the network."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote

MARKDOWN = {".md", ".markdown"}
LINK = re.compile(r"!?\[[^\]]*\]\(([^)]*)\)")
INLINE_CODE = re.compile(r"(`+)(.*?)\1")
HEADING = re.compile(r"^#{1,6}[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def anchor(text: str) -> str:
    text = MD_LINK.sub(r"\1", text)
    text = INLINE_CODE.sub(r"\2", text).strip().lower()
    text = re.sub(r"[^\w\s-]", "", text)
    return text.replace(" ", "-")


def text_lines(path: Path):
    fence = ""
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.lstrip()
        if fence:
            if stripped.startswith(fence) and set(stripped.strip()) == {fence[0]}:
                fence = ""
            continue
        match = FENCE.match(line)
        if match:
            fence = match.group(1)
            continue
        yield number, line


def headings(path: Path) -> set[str]:
    found = set()
    for _, line in text_lines(path):
        match = HEADING.match(line)
        if match:
            found.add(anchor(match.group(1)))
    return found


def clean_target(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("<") and ">" in raw:
        return raw[1 : raw.index(">")]
    parts = raw.split()
    return parts[0] if parts else ""


def is_external(target: str) -> bool:
    return target.lower().startswith(("http://", "https://", "mailto:"))


def markdown_files(paths: list[Path]) -> list[Path]:
    files = []
    for path in paths:
        if path.is_dir():
            files.extend(
                item
                for item in sorted(path.rglob("*"))
                if item.is_file() and item.suffix.lower() in MARKDOWN
            )
        else:
            files.append(path)
    return files


def is_markdown(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in MARKDOWN


def check_link(source: Path, target: str, anchors_of):
    file_part, _, fragment = target.partition("#")
    file_part = unquote(file_part)
    fragment = unquote(fragment)
    if not file_part:
        destination = source
        if fragment and fragment not in anchors_of(source):
            return False
        return True
    destination = source.parent / file_part
    if not destination.exists():
        return False
    if not fragment:
        return True
    if not is_markdown(destination):
        return destination.is_dir()
    return fragment in anchors_of(destination)


def scan(files: list[Path]):
    cache: dict[Path, set[str]] = {}

    def anchors_of(path: Path) -> set[str]:
        if path not in cache:
            cache[path] = headings(path)
        return cache[path]

    dead = []
    skipped = 0
    for source in files:
        for number, raw in text_lines(source):
            line = INLINE_CODE.sub("", raw)
            for match in LINK.finditer(line):
                target = clean_target(match.group(1))
                if not target:
                    continue
                if is_external(target):
                    skipped += 1
                    continue
                if not check_link(source, target, anchors_of):
                    dead.append((source, number, target))
    return dead, skipped


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("usage: python mdtrail.py PATH [PATH ...]", file=sys.stderr)
        return 2
    paths = [Path(arg) for arg in args]
    missing = [path for path in paths if not path.exists()]
    for path in missing:
        print(f"mdtrail: no such path: {path}", file=sys.stderr)
    if missing:
        return 2
    dead, skipped = scan(markdown_files(paths))
    for source, number, target in dead:
        print(f"{source}:{number}: dead link: {target}")
    print(f"Skipped {skipped} web or mail link(s).")
    return 1 if dead else 0


if __name__ == "__main__":
    raise SystemExit(main())
