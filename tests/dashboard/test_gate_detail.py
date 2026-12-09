import json

from snodo.dashboard.gate_detail import gate_detail


def test_gate_detail_lists_blocked_attempts_newest_first(tmp_path):
    task = tmp_path / ".snodo" / "tasks" / "work"
    (task / "attempts").mkdir(parents=True)
    (task / "state.json").write_text(json.dumps({"status": "blocked", "starting_branch": "feature/work"}))
    for stamp, validator, message in ((100, "quality", "first issue"), (200, "tests", "second issue")):
        (task / "attempts" / f"{stamp}.json").write_text(json.dumps({
            "completed_at": stamp, "job_id": f"job-{stamp}", "starting_branch": "feature/work",
            "halt": {"status": "blocked", "reason": "blocked", "validator_results": [
                {"severity": "blocker", "validator_id": validator, "message": message},
            ]},
        }))
    result = gate_detail(tmp_path, {"task_id": "work", "plan": "release", "resolution": "needs_action"})
    assert len(result["attempts"]) == 2
    assert result["attempts"][0]["validators"] == ["tests"]
    assert result["attempts"][0]["messages"] == ["second issue"]
    assert result["verdict"].startswith("Needs action: blocked in plan release")


def test_gate_detail_missing_task_is_safe(tmp_path):
    result = gate_detail(tmp_path, {"task_id": "missing", "plan": "old", "resolution": "obsolete"})
    assert "Obsolete" in result["verdict"]
    assert result["attempts"] == []
