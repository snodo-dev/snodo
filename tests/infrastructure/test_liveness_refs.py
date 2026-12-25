"""Tests for mapping liveness identities back to plan task ids."""

import pytest

from snodo.infrastructure.liveness_refs import plan_task_ref


@pytest.mark.parametrize(
    "raw",
    [
        "3.1_usage_models_down_fresh_j_ab12cd34ef56",
        "3.1_usage_models_down_fresh_0123456789ab",
        "3.1_usage_models_down_fix_2",
        "3.1_usage_models_down_fix_1_fresh_0123456789ab",
        "3.1_usage_models_down_fresh_j_ab12cd34ef56_fix_12",
        "3.1_usage_models_down_fix_1_fix_2_fresh_j_ab12cd34ef56",
    ],
)
def test_strips_retry_and_recovery_suffixes(raw):
    assert plan_task_ref(raw) == "3.1_usage_models_down"


def test_known_plan_id_is_returned_unchanged():
    raw = "3.1_usage_models_down_fresh_0123456789ab"
    assert plan_task_ref(raw, known={raw}) == raw


@pytest.mark.parametrize(
    "raw",
    [
        "6.1_fresh_cache_layer",
        "6.1_fix_cache_layer",
        "6.1_fresh_abc123",
        "6.1_fresh_j_AB12CD34EF56",
        "6.1_fresh_j_ab12cd34ef5",
        "6.1_fix_2a",
        "3.1_x_fresh_0123456789ab_extra",
    ],
)
def test_other_shapes_and_legitimate_ids_are_left_alone(raw):
    assert plan_task_ref(raw) == raw


@pytest.mark.parametrize("raw", ["", None, 123, ["3.1_x"], object()])
def test_empty_and_non_string_input_returns_empty(raw):
    assert plan_task_ref(raw) == ""
