"""Tests for the CLI plan-run end cloud view emission."""

from unittest.mock import MagicMock, patch

from snodo.cli.commands.plan_cloud_end import emit_plan_end


def test_emit_plan_end_calls_cloud_views_once_without_force(tmp_path):
    audit_log = MagicMock()
    with patch(
        "snodo.cli.commands.plan_cloud_end.emit_plan_cloud_views"
    ) as cloud_views:
        assert emit_plan_end(audit_log, tmp_path, "example") is None

    cloud_views.assert_called_once_with(audit_log, tmp_path, "example")
    assert "force" not in cloud_views.call_args.kwargs


def test_emit_plan_end_swallows_exception(tmp_path):
    audit_log = MagicMock()
    with patch(
        "snodo.cli.commands.plan_cloud_end.emit_plan_cloud_views",
        side_effect=RuntimeError("cloud unavailable"),
    ) as cloud_views:
        assert emit_plan_end(audit_log, tmp_path, "example") is None

    cloud_views.assert_called_once_with(audit_log, tmp_path, "example")
