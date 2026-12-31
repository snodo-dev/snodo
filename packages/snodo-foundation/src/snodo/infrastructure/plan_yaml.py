"""Read plan YAML files, reusing unchanged results across calls.

A project can hold hundreds of plans, and one answer may inspect the same
``plan.yml`` several times. Parsing is expensive, so a successful read is
kept beside the file's identity (modification time in nanoseconds, size and
inode). A later call whose stat matches is answered without opening the file.
Failures are never kept, and every caller receives its own copy so that one
caller's edits cannot leak into the next.
"""

from __future__ import annotations

import copy
import os
import threading
from collections import OrderedDict

import yaml

MAX_CACHED_FILES = 4096


def _loader():
    """Return the fastest loader that still cannot build arbitrary objects."""
    return getattr(yaml, "CSafeLoader", None) or yaml.SafeLoader


_cache: OrderedDict[str, tuple[tuple[int, int, int], dict]] = OrderedDict()
_lock = threading.Lock()


def read_plan_yaml(path: str | os.PathLike[str]) -> dict:
    """Return the parsed contents of a plan YAML file as a dictionary."""
    key = os.fspath(path)
    stat = os.stat(path)
    signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)

    with _lock:
        cached = _cache.get(key)
        if cached is not None and cached[0] == signature:
            _cache.move_to_end(key)
            return copy.deepcopy(cached[1])

    with open(path, "rb") as handle:
        raw = handle.read()

    text = raw.decode("utf-8")
    if not text.strip():
        data = {}
    else:
        parsed = yaml.load(text, Loader=_loader())
        if not isinstance(parsed, dict):
            raise ValueError(f"plan YAML is not a mapping: {key}")
        data = parsed

    with _lock:
        _cache[key] = (signature, data)
        _cache.move_to_end(key)
        while len(_cache) > MAX_CACHED_FILES:
            _cache.popitem(last=False)

    return copy.deepcopy(data)
