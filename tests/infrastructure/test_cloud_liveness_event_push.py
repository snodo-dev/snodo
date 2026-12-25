"""Every liveness delivery also flushes the project's pending audit events."""

import logging
from unittest.mock import patch

import pytest

from snodo.infrastructure import cloud_liveness


@pytest.fixture(autouse=True)
def _clean_liveness_state():
    cloud_liveness.reset_liveness_state()
    yield
    cloud_liveness.reset_liveness_state()


def _snapshot(*, live: bool) -> dict:
    """A complete snapshot body: one in-progress plan or one completed plan."""
    if live:
        plans = [{
            "name": "wave8",
            "total": 2,
            "status_counts": {"in_progress": 1, "pending": 1},
            "tasks": [
                {"id": "2.1", "status": "in_progress"},
                {"id": "2.2", "status": "pending"},
            ],
        }]
    else:
        plans = [{
            "name": "wave8",
            "total": 1,
            "status_counts": {"completed": 1},
        }]
    return {
        "session_id": "sess_test",
        "project_id": "local:test123",
        "scope": "local",
        "display_name": "myproj",
        "run_started_at": "2026-09-02T21:10:04+00:00",
        "plans": plans,
        "tasks": [],
        "jobs": [],
        "task_status_counts": {},
        "job_status_counts": {},
        "last_event": None,
        "last_activity_at": None,
        "snapshot_at": "2026-09-02T21:15:00+00:00",
    }


def _run_deliver(snapshot, *, root="/tmp/myproj", delivering=None, event_push=None):
    posts, events, floors = [], [], []

    def fake_post(body, config=None, project_root=None, include_mock=False):
        posts.append({
            "body": body,
            "config": config,
            "project_root": project_root,
            "include_mock": include_mock,
        })
        return (True, None, False)

    def fake_events(project_root):
        events.append(project_root)
        if event_push is not None:
            event_push(project_root)

    def fake_floor(*args, **kwargs):
        floors.append((args, kwargs))

    with patch.object(cloud_liveness, "build_liveness_snapshot",
                      lambda _session_id, _root: snapshot), \
            patch.object(cloud_liveness, "_post_snapshot", fake_post), \
            patch.object(cloud_liveness, "push_pending_events", fake_events), \
            patch.object(cloud_liveness, "_schedule_floor", fake_floor):
        cloud_liveness._deliver("sess_test", root)

    return posts, events, floors


def test_live_delivery_pushes_pending_events_once_and_arms_the_floor():
    root = "/tmp/myproj"
    snapshot = _snapshot(live=True)

    posts, events, floors = _run_deliver(snapshot, root=root)

    assert events == [root]
    assert len(posts) == 1
    assert posts[0]["body"] == snapshot
    assert len(floors) == 1
    assert floors[0][0] == ("sess_test", root, None)


def test_settled_delivery_pushes_pending_events_once_and_arms_no_floor():
    root = "/tmp/myproj"
    snapshot = _snapshot(live=False)

    posts, events, floors = _run_deliver(snapshot, root=root)

    assert events == [root]
    assert len(posts) == 1
    assert posts[0]["body"] == snapshot
    assert floors == []


@pytest.mark.parametrize("snapshot", [
    None,
    {
        "session_id": "sess_test",
        "project_id": "",
        "scope": "",
        "display_name": "myproj",
        "run_started_at": None,
        "plans": [],
        "tasks": [],
        "jobs": [],
        "task_status_counts": {},
        "job_status_counts": {},
        "last_event": None,
        "last_activity_at": None,
        "snapshot_at": "2026-09-02T21:15:00+00:00",
    },
])
def test_empty_delivery_still_pushes_pending_events_once_and_arms_no_floor(snapshot):
    root = "/tmp/myproj"

    posts, events, floors = _run_deliver(snapshot, root=root)

    assert events == [root]
    assert posts == []
    assert floors == []


def test_raising_event_push_is_swallowed_and_floor_still_armed(caplog):
    root = "/tmp/myproj"
    snapshot = _snapshot(live=True)

    def boom(_project_root):
        raise RuntimeError("event push exploded")

    with caplog.at_level(logging.DEBUG,
                         logger="snodo.infrastructure.cloud_liveness"):
        posts, events, floors = _run_deliver(
            snapshot, root=root, event_push=boom,
        )

    assert events == [root]
    assert len(posts) == 1
    assert len(floors) == 1
    assert "Pending event push skipped" in caplog.text
