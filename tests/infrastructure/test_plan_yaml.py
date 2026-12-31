"""Reading plan YAML without re-opening unchanged files."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from snodo.infrastructure import plan_yaml
from snodo.infrastructure.plan_yaml import read_plan_yaml


@pytest.fixture(autouse=True)
def _clear_cache():
    plan_yaml._cache.clear()
    yield
    plan_yaml._cache.clear()


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def test_second_read_opens_no_file(tmp_path, monkeypatch):
    path = tmp_path / "plan.yml"
    _write(path, "name: demo\n")

    opened = []
    real_open = open

    def counting_open(file, *args, **kwargs):
        opened.append(file)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", counting_open)
    assert read_plan_yaml(path) == {"name": "demo"}
    assert len(opened) == 1
    assert read_plan_yaml(path) == {"name": "demo"}
    assert len(opened) == 1


def test_changed_content_same_size_is_read_again(tmp_path):
    path = tmp_path / "plan.yml"
    _write(path, "name: one\n")
    assert read_plan_yaml(path) == {"name": "one"}
    stat = path.stat()

    _write(path, "name: two\n")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert read_plan_yaml(path) == {"name": "two"}


def test_replaced_file_is_read_again(tmp_path):
    path = tmp_path / "plan.yml"
    _write(path, "name: old\n")
    assert read_plan_yaml(path) == {"name": "old"}

    replacement = tmp_path / "replacement.yml"
    _write(replacement, "name: new\n")
    os.replace(replacement, path)
    assert read_plan_yaml(path) == {"name": "new"}


def test_empty_file_is_empty_mapping(tmp_path):
    path = tmp_path / "plan.yml"
    _write(path, "")
    assert read_plan_yaml(path) == {}


def test_missing_file_raises(tmp_path):
    with pytest.raises(OSError):
        read_plan_yaml(tmp_path / "missing.yml")


def test_unreadable_file_raises(tmp_path, monkeypatch):
    path = tmp_path / "plan.yml"
    _write(path, "name: demo\n")

    def deny(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr("builtins.open", deny)
    with pytest.raises(OSError):
        read_plan_yaml(path)


def test_broken_yaml_raises_and_is_not_cached(tmp_path):
    path = tmp_path / "plan.yml"
    _write(path, "name: [unterminated\n")
    with pytest.raises(yaml.YAMLError):
        read_plan_yaml(path)
    _write(path, "name: fixed\n")
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert read_plan_yaml(path) == {"name": "fixed"}


@pytest.mark.parametrize("text", ["- one\n- two\n", "just a string\n"])
def test_non_dictionary_raises(tmp_path, text):
    path = tmp_path / "plan.yml"
    _write(path, text)
    with pytest.raises(ValueError):
        read_plan_yaml(path)


def test_python_object_tag_is_refused(tmp_path):
    path = tmp_path / "plan.yml"
    _write(path, "name: !!python/object/apply:os.system ['echo hi']\n")
    with pytest.raises(yaml.YAMLError):
        read_plan_yaml(path)


def test_caller_changes_do_not_reach_next_caller(tmp_path):
    path = tmp_path / "plan.yml"
    _write(path, "name: demo\nnested:\n  values: [1, 2]\n")
    first = read_plan_yaml(path)
    first["name"] = "changed"
    first["nested"]["values"].append(3)
    assert read_plan_yaml(path) == {"name": "demo", "nested": {"values": [1, 2]}}


def test_without_faster_loader_result_matches(tmp_path, monkeypatch):
    path = tmp_path / "plan.yml"
    _write(path, "name: demo\nitems:\n  - one\n  - two\n")
    with_fast = read_plan_yaml(path)
    plan_yaml._cache.clear()
    monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    assert read_plan_yaml(path) == with_fast


def test_cache_is_bounded_and_evicts_oldest(tmp_path, monkeypatch):
    monkeypatch.setattr(plan_yaml, "MAX_CACHED_FILES", 2)
    paths = []
    for index in range(3):
        path = tmp_path / f"plan{index}.yml"
        _write(path, f"name: plan{index}\n")
        paths.append(path)
        assert read_plan_yaml(path) == {"name": f"plan{index}"}
    assert len(plan_yaml._cache) == 2
    assert str(paths[0]) not in plan_yaml._cache
