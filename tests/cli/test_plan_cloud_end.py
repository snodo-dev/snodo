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


def test_emit_plan_end_emits_then_pushes_pending_events(tmp_path):
    audit_log = MagicMock()
    calls = []

    def record_emit(*args, **kwargs):
        calls.append(("emit", args, kwargs))

    def record_push(*args, **kwargs):
        calls.append(("push", args, kwargs))

    with (
        patch(
            "snodo.cli.commands.plan_cloud_end.emit_plan_cloud_views",
            side_effect=record_emit,
        ),
        patch(
            "snodo.cli.commands.plan_cloud_end.push_pending_events",
            side_effect=record_push,
        ),
    ):
        assert emit_plan_end(audit_log, tmp_path, "example") is None

    assert calls == [
        ("emit", (audit_log, tmp_path, "example"), {}),
        ("push", (tmp_path,), {}),
    ]


def test_emit_plan_end_pushes_when_emit_raises(tmp_path):
    audit_log = MagicMock()
    with (
        patch(
            "snodo.cli.commands.plan_cloud_end.emit_plan_cloud_views",
            side_effect=RuntimeError("cloud unavailable"),
        ),
        patch(
            "snodo.cli.commands.plan_cloud_end.push_pending_events",
        ) as push,
    ):
        assert emit_plan_end(audit_log, tmp_path, "example") is None

    push.assert_called_once_with(tmp_path)


def test_emit_plan_end_swallows_push_exception(tmp_path):
    audit_log = MagicMock()
    with (
        patch(
            "snodo.cli.commands.plan_cloud_end.emit_plan_cloud_views",
        ) as cloud_views,
        patch(
            "snodo.cli.commands.plan_cloud_end.push_pending_events",
            side_effect=RuntimeError("push unavailable"),
        ) as push,
    ):
        assert emit_plan_end(audit_log, tmp_path, "example") is None

    cloud_views.assert_called_once_with(audit_log, tmp_path, "example")
    push.assert_called_once_with(tmp_path)
