#!/usr/bin/env python3
"""mdtrail: find dead links between Markdown files without the network."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote

MARKDOWN = {".md", ".markdown"}
TARGET = r"((?:[^()]|\([^()]*\))*)"
LINK = re.compile(rf"!?\[[^\]]*\]\({TARGET}\)")
INLINE_CODE = re.compile(r"(`+)(.*?)\1")
HEADING = re.compile(r"^#{1,6}[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
FENCE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
MD_LINK = re.compile(rf"\[([^\]]*)\]\({TARGET}\)")
HTML_TAG = re.compile(r"<[^>]+>")
HTML_ANCHOR = re.compile(r"\b(?:id|name)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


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


def html_anchors(line: str) -> set[str]:
    found = set()
    for tag in HTML_TAG.finditer(INLINE_CODE.sub("", line)):
        for match in HTML_ANCHOR.finditer(tag.group(0)):
            value = match.group(1) or match.group(2)
            if value:
                found.add(value)
    return found


def anchors(path: Path) -> set[str]:
    found = set()
    for _, line in text_lines(path):
        if match := HEADING.match(line):
            found.add(anchor(match.group(1)))
        found.update(html_anchors(line))
    return found


def clean_target(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("<") and ">" in raw:
        return raw[1 : raw.index(">")]
    parts = raw.split()
    return parts[0] if parts else ""


def is_external(target: str) -> bool:
    return bool(SCHEME.match(target)) or target.startswith("//")


def skipped_dir(name: str) -> bool:
    return name == "node_modules" or name.startswith(".")


def walk_markdown(folder: Path):
    for item in sorted(folder.iterdir()):
        if item.is_dir() and not skipped_dir(item.name):
            yield from walk_markdown(item)
        elif item.is_file() and item.suffix.lower() in MARKDOWN:
            yield item


def markdown_files(paths: list[Path]) -> list[Path]:
    files = []
    for path in paths:
        files.extend(walk_markdown(path) if path.is_dir() else [path])
    return files


def is_markdown(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in MARKDOWN


def check_link(source: Path, target: str, anchors_of, root: Path | None = None):
    root = Path.cwd() if root is None else root
    file_part, _, fragment = target.partition("#")
    file_part = unquote(file_part)
    fragment = unquote(fragment)
    if not file_part:
        return not fragment or fragment in anchors_of(source)
    if file_part.startswith("/"):
        destination = root / file_part.lstrip("/")
    else:
        destination = source.parent / file_part
    if not destination.exists():
        return False
    if not fragment or not is_markdown(destination):
        return True
    return fragment in anchors_of(destination)


def scan(files: list[Path], root: Path | None = None, unreadable=None):
    root = Path.cwd() if root is None else root
    bad = [] if unreadable is None else unreadable
    cache: dict[Path, set[str]] = {}

    def anchors_of(path: Path) -> set[str]:
        if path not in cache:
            try:
                cache[path] = anchors(path)
            except UnicodeDecodeError:
                cache[path] = set()
                if path not in bad:
                    bad.append(path)
        return cache[path]

    dead = []
    skipped = 0
    for source in files:
        try:
            lines = list(text_lines(source))
        except UnicodeDecodeError:
            if source not in bad:
                bad.append(source)
            continue
        for number, raw in lines:
            line = INLINE_CODE.sub("", raw)
            for match in LINK.finditer(line):
                target = clean_target(match.group(1))
                if not target:
                    continue
                if is_external(target):
                    skipped += 1
                    continue
                if not check_link(source, target, anchors_of, root):
                    dead.append((source, number, target))
    return dead, skipped


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("usage: python3 mdtrail.py PATH [PATH ...]", file=sys.stderr)
        return 2
    paths = [Path(arg) for arg in args]
    missing = [path for path in paths if not path.exists()]
    for path in missing:
        print(f"mdtrail: no such path: {path}", file=sys.stderr)
    if missing:
        return 2
    unreadable: list[Path] = []
    dead, skipped = scan(markdown_files(paths), Path.cwd(), unreadable)
    for source, number, target in dead:
        print(f"{source}:{number}: dead link: {target}")
    print(f"Skipped {skipped} web or mail link(s).")
    for path in unreadable:
        print(f"mdtrail: cannot read as UTF-8: {path}", file=sys.stderr)
    if unreadable:
        return 2
    return 1 if dead else 0


if __name__ == "__main__":
    raise SystemExit(main())
