"""The plan detail builder lives in foundation and takes an optional live block reader."""

import json
from pathlib import Path

import yaml

from snodo.infrastructure import plan_detail
from snodo.web.plan_detail_view import build_plan_detail as build_dashboard_detail


def write_plan(tmp_path):
    directory = tmp_path / ".snodo" / "plans" / "example"
    directory.mkdir(parents=True)
    (directory / "plan.yml").write_text(yaml.safe_dump({
        "name": "example",
        "intent": "Build it",
        "waves": [{"id": 1, "tasks": ["a"]}],
    }), encoding="utf-8")
    (directory / "status.json").write_text(json.dumps({"tasks": {"a": "done"}}), encoding="utf-8")
    return directory


def test_builder_keys_match_web_wrapper(tmp_path):
    write_plan(tmp_path)
    detail = plan_detail.build_plan_detail(tmp_path, "example")
    dashboard = build_dashboard_detail(tmp_path, "example")
    assert isinstance(detail, dict)
    assert set(detail) == set(dashboard)


def test_now_is_empty_without_reader(tmp_path):
    write_plan(tmp_path)
    assert plan_detail.build_plan_detail(tmp_path, "example")["now"] == {}


def test_now_reader_controls_live_block(tmp_path):
    write_plan(tmp_path)
    detail = plan_detail.build_plan_detail(tmp_path, "example", now_reader=lambda *args: {"x": 1})
    assert detail["now"] == {"x": 1}


def test_now_reader_failure_degrades_to_empty(tmp_path):
    write_plan(tmp_path)
    def fail(*args):
        raise OSError("unavailable")

    detail = plan_detail.build_plan_detail(tmp_path, "example", now_reader=fail)
    assert detail["now"] == {}
    assert detail["tasks"]["a"]["status"] == "done"


def test_moved_module_has_no_web_imports():
    source = Path(plan_detail.__file__).read_text(encoding="utf-8")
    assert "snodo.web" not in source
