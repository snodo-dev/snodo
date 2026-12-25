from snodo.infrastructure.plan_task_spec import (
    MAX_SPEC_BYTES as INFRA_MAX_SPEC_BYTES,
    TRUNCATION_MARKER as INFRA_TRUNCATION_MARKER,
    _safe_name as infra_safe_name,
    read_task_spec as infra_read_task_spec,
)
from snodo.web.task_spec import MAX_SPEC_BYTES, TRUNCATION_MARKER, _safe_name, read_task_spec


def test_moved_helpers_are_the_same_objects() -> None:
    assert infra_safe_name is _safe_name
    assert infra_read_task_spec is read_task_spec
    assert INFRA_MAX_SPEC_BYTES is MAX_SPEC_BYTES
    assert INFRA_TRUNCATION_MARKER is TRUNCATION_MARKER


def test_safe_name_rejects_path_separator_and_accepts_dotted_task_id() -> None:
    assert not infra_safe_name("a/b")
    assert not infra_safe_name("a\\b")
    assert infra_safe_name("1.1_example")
