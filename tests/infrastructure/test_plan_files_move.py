import ast
from pathlib import Path

from snodo.infrastructure import plan_detail, plan_files
from snodo.web import plan_stage


def test_moved_helpers_are_the_same_objects() -> None:
    assert plan_files._plan_dir is plan_detail._plan_dir
    assert plan_files._read_file is plan_detail._read_file
    assert plan_files._inside is plan_stage._inside
    assert plan_files._jobs is plan_stage._jobs
    assert plan_files._metadata is plan_stage._metadata
    assert plan_files._tail is plan_stage._tail
    assert plan_files._redact is plan_stage._redact
    assert plan_files.MAX_LOG_BYTES is plan_stage.MAX_LOG_BYTES
    assert plan_files.MAX_JOBS is plan_stage.MAX_JOBS
    assert plan_files._plan_dir is plan_stage._plan_dir
    assert plan_files._read_file is plan_stage._read_file


def test_plan_stage_does_not_import_from_plan_detail() -> None:
    source = Path(plan_stage.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.module != "snodo.web.plan_detail"
        elif isinstance(node, ast.Import):
            assert all(alias.name != "snodo.web.plan_detail" for alias in node.names)
