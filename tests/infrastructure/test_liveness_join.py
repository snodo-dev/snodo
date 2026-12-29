"""Tests for liveness join-key annotation and per-lease wire shaping."""

from copy import deepcopy
import json

from snodo.infrastructure.liveness_join import (
    JOIN_MIN_INTERFACE,
    annotate_plans,
    wire_for_lease,
)

JOIN_MIN_INTERFACE_EXPECTED = 12


def _snapshot():
    return {
        "session_id": "sess_join",
        "project_id": "local:project",
        "scope": "local",
        "display_name": "project",
        "plans": [
            {
                "name": "plan_folder",
                "plan_name": "plan_folder",
                "queue": "nightly",
                "total": 2,
                "status_counts": {"in_progress": 1, "pending": 1},
                "waves": [
                    {
                        "id": 1,
                        "total": 1,
                        "status_counts": {"in_progress": 1},
                        "tasks": [
                            {
                                "id": "1.1",
                                "task_ref": "1.1",
                                "status": "in_progress",
                                "jobs": [
                                    {
                                        "id": "j_wave",
                                        "status": "running",
                                        "task_ref": "1.1",
                                        "started_at": "2026-12-25T10:00:00+00:00",
                                    }
                                ],
                            }
                        ],
                    }
                ],
                "tasks": [
                    {
                        "id": "2.1",
                        "task_ref": "2.1",
                        "status": "pending",
                        "jobs": [
                            {
                                "id": "j_plan_task",
                                "status": "running",
                                "task_ref": "2.1",
                                "started_at": "2026-12-25T10:00:00+00:00",
                            }
                        ],
                    }
                ],
            },
            {
                "name": "done_plan",
                "plan_name": "done_plan",
                "total": 1,
                "status_counts": {"completed": 1},
            },
        ],
        "tasks": [
            {
                "id": "t_top",
                "task_ref": "t_top",
                "status": "running",
                "jobs": [
                    {
                        "id": "j_top_task",
                        "status": "running",
                        "task_ref": "t_top",
                        "started_at": "2026-12-25T10:00:00+00:00",
                    }
                ],
            }
        ],
        "jobs": [
            {
                "id": "j_top",
                "task_ref": "t_top",
                "status": "running",
                "started_at": "2026-12-25T10:00:00+00:00",
            }
        ],
        "recons": [
            {
                "id": "rec_live",
                "query": "q",
                "agent_count": 1,
                "started_at": "2026-12-25T10:00:00+00:00",
            }
        ],
        "task_status_counts": {"in_progress": 1, "pending": 1, "running": 1},
        "job_status_counts": {"running": 1},
        "last_event": None,
        "last_activity_at": "2026-12-25T10:00:01+00:00",
        "snapshot_at": "2026-12-25T10:00:02+00:00",
        "calls": [
            {
                "id": "call_1",
                "role": "coder",
                "model": "m",
                "task_ref": "1.1",
                "started_at": "2026-12-25T10:00:00+00:00",
            }
        ],
    }


def _legacy_task(task):
    stripped = {k: v for k, v in task.items() if k != "task_ref"}
    if "jobs" in stripped:
        stripped["jobs"] = [
            {k: v for k, v in job.items() if k != "task_ref"}
            for job in stripped["jobs"]
        ]
    return stripped


def _legacy_body(snapshot, *, keep_v6):
    body = {}
    for key, value in snapshot.items():
        if key == "recons" and not keep_v6:
            continue
        if key == "calls":
            continue
        if key == "plans":
            plans = []
            for plan in value:
                stripped = {k: v for k, v in plan.items() if k != "plan_name"}
                if not keep_v6:
                    stripped = {k: v for k, v in stripped.items() if k != "queue"}
                if "waves" in stripped:
                    stripped["waves"] = [
                        {
                            **wave,
                            "tasks": [
                                _legacy_task(task) for task in wave.get("tasks", [])
                            ],
                        }
                        if "tasks" in wave
                        else dict(wave)
                        for wave in stripped["waves"]
                    ]
                if "tasks" in stripped:
                    stripped["tasks"] = [
                        _legacy_task(task) for task in stripped["tasks"]
                    ]
                plans.append(stripped)
            value = plans
        elif key == "tasks":
            value = [_legacy_task(task) for task in value]
        body[key] = value
    return body


def test_annotate_plans_sets_plan_name_equal_to_name():
    plans = [
        {"name": "alpha", "total": 1, "status_counts": {}},
        {"name": "beta", "plan_name": "stale", "total": 2, "status_counts": {}},
    ]

    result = annotate_plans(plans)

    assert result == plans
    assert [plan["plan_name"] for plan in plans] == ["alpha", "beta"]
    assert [plan["plan_name"] for plan in result] == [plan["name"] for plan in result]


def test_join_gate_is_interface_12():
    assert JOIN_MIN_INTERFACE == JOIN_MIN_INTERFACE_EXPECTED


def test_interface_5_matches_the_legacy_body_without_join_keys():
    snapshot = _snapshot()
    expected = _legacy_body(snapshot, keep_v6=False)

    body = wire_for_lease(snapshot, 5)

    assert body == expected
    assert json.dumps(body) == json.dumps(expected)
    assert "recons" not in body
    assert all("queue" not in plan for plan in body["plans"])


def test_interface_6_matches_the_legacy_body_with_recons_and_queue():
    snapshot = _snapshot()
    expected = _legacy_body(snapshot, keep_v6=True)

    body = wire_for_lease(snapshot, 6)

    assert body == expected
    assert json.dumps(body) == json.dumps(expected)
    assert body["recons"] == snapshot["recons"]
    assert body["plans"][0]["queue"] == "nightly"
    assert "plan_name" not in body["plans"][0]


def test_interface_11_strips_every_join_key_but_keeps_top_level_job_task_ref():
    snapshot = _snapshot()

    body = wire_for_lease(snapshot, 11)

    assert "calls" not in body
    for plan in body["plans"]:
        assert "plan_name" not in plan
    for task in body["tasks"]:
        assert "task_ref" not in task
        assert all("task_ref" not in job for job in task["jobs"])
    plan = body["plans"][0]
    for task in plan["tasks"]:
        assert "task_ref" not in task
        assert all("task_ref" not in job for job in task["jobs"])
    for wave in plan["waves"]:
        for task in wave["tasks"]:
            assert "task_ref" not in task
            assert all("task_ref" not in job for job in task["jobs"])
    assert body["jobs"][0]["task_ref"] == "t_top"
    assert body["recons"] == snapshot["recons"]
    assert plan["queue"] == "nightly"


def test_interface_12_keeps_every_join_key():
    snapshot = _snapshot()

    body = wire_for_lease(snapshot, 12)

    assert body == snapshot
    assert body["calls"] == snapshot["calls"]
    assert all(plan["plan_name"] == plan["name"] for plan in body["plans"])
    assert body["tasks"][0]["task_ref"] == "t_top"
    assert body["tasks"][0]["jobs"][0]["task_ref"] == "t_top"
    plan = body["plans"][0]
    assert plan["plan_name"] == "plan_folder"
    assert plan["tasks"][0]["task_ref"] == "2.1"
    assert plan["tasks"][0]["jobs"][0]["task_ref"] == "2.1"
    assert plan["waves"][0]["tasks"][0]["task_ref"] == "1.1"
    assert plan["waves"][0]["tasks"][0]["jobs"][0]["task_ref"] == "1.1"
    assert body["jobs"][0]["task_ref"] == "t_top"


def test_missing_interface_number_behaves_like_5():
    snapshot = _snapshot()

    assert wire_for_lease(snapshot, None) == wire_for_lease(snapshot, 5)


def test_wire_for_lease_returns_a_new_object_and_never_mutates_the_input():
    snapshot = _snapshot()
    before = deepcopy(snapshot)

    for version in (None, 5, 6, 11, 12):
        body = wire_for_lease(snapshot, version)
        assert body is not snapshot
        assert snapshot == before

    assert "plan_name" in snapshot["plans"][0]
    assert "task_ref" in snapshot["plans"][0]["waves"][0]["tasks"][0]
    assert "calls" in snapshot

def test_interface_14_sends_recon_agents():
    snapshot = _snapshot()
    snapshot["recons"][0]["agents"] = [
        {
            "lane": 0,
            "model": "model-a",
            "turns": 2,
            "last_event": "tool_turn",
            "last_tool": "read_file",
            "last_activity_at": "2026-12-29T00:00:02+00:00",
        },
    ]

    body = wire_for_lease(snapshot, 14)

    assert body == snapshot
    assert body["recons"][0]["agents"] == snapshot["recons"][0]["agents"]


def test_older_interfaces_match_todays_body_without_recon_agents():
    snapshot = _snapshot()
    snapshot["recons"][0]["agents"] = [
        {
            "lane": 0,
            "model": "model-a",
            "turns": 0,
            "last_event": None,
            "last_tool": None,
            "last_activity_at": None,
        },
    ]
    old_snapshot = deepcopy(snapshot)
    old_snapshot["recons"][0].pop("agents")
    before = deepcopy(snapshot)

    for version in (None, 6, 12, 13):
        body = wire_for_lease(snapshot, version)
        assert body == wire_for_lease(old_snapshot, version)
        if version is not None:
            assert "agents" not in body["recons"][0]
        assert snapshot == before

    assert "recons" not in wire_for_lease(snapshot, None)
    assert "agents" in snapshot["recons"][0]
