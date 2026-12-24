"""Read-only contract tests for the cloud plan-graph builder."""

import json
from pathlib import Path

import yaml

from snodo.infrastructure import plan_graph_delivery, plan_graph_validators
from snodo.infrastructure.plan_graph import build_plan_graph, plan_graph_digest


def write_plan(root: Path, plan_name: str = "example", *, waves=None, intent="Build it",
               intent_ref=None, status=None, plan_text=None) -> Path:
    directory = root / ".snodo" / "plans" / plan_name
    directory.mkdir(parents=True, exist_ok=True)
    if plan_text is not None:
        (directory / "plan.yml").write_text(plan_text, encoding="utf-8")
    else:
        data = {
            "name": plan_name,
            "intent": intent,
            "waves": waves if waves is not None else [{"id": 1, "tasks": ["1.1_a"]}],
        }
        if intent_ref is not None:
            data["intent_ref"] = intent_ref
        (directory / "plan.yml").write_text(yaml.safe_dump(data), encoding="utf-8")
    if status is not None:
        (directory / "status.json").write_text(json.dumps(status), encoding="utf-8")
    return directory


def write_spec(directory: Path, wave: str, task_ref: str, text: str) -> None:
    wave_dir = directory / f"wave_{wave}"
    wave_dir.mkdir(parents=True, exist_ok=True)
    (wave_dir / f"{task_ref}_task.md").write_text(text, encoding="utf-8")


def write_attempt(root: Path, task_ref: str, name: str, record: dict) -> None:
    directory = root / ".snodo" / "tasks" / task_ref / "attempts"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(json.dumps(record), encoding="utf-8")


def write_state(root: Path, task_ref: str, record: dict) -> None:
    directory = root / ".snodo" / "tasks" / task_ref
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "state.json").write_text(json.dumps(record), encoding="utf-8")


def test_two_wave_plan_produces_waves_and_depends_on(tmp_path):
    directory = write_plan(
        tmp_path,
        waves=[
            {"id": 1, "depends_on": [], "tasks": ["1.1_a"]},
            {"id": 2, "depends_on": [1], "tasks": ["2.1_b"]},
        ],
        status={"tasks": {"1.1_a": {"status": "completed"}}, "integration": {"branch": "plan/x"}},
    )
    write_spec(directory, "1", "1.1_a", "Files that may change: a.py\n")
    write_spec(directory, "2", "2.1_b", "Files that may change: b.py\n")
    graph = build_plan_graph(tmp_path, "example", queue="my-queue")
    assert graph["graph_version"] == 1
    assert graph["plan_name"] == "example"
    assert graph["queue"] == "my-queue"
    assert graph["integration_branch"] == "plan/x"
    assert graph["waves"] == [
        {
            "wave_id": "1",
            "depends_on": [],
            "tasks": [graph["waves"][0]["tasks"][0]],
        },
        {
            "wave_id": "2",
            "depends_on": ["1"],
            "tasks": [graph["waves"][1]["tasks"][0]],
        },
    ]
    assert graph["waves"][0]["tasks"][0]["task_ref"] == "1.1_a"
    assert graph["waves"][1]["tasks"][0]["task_ref"] == "2.1_b"
    assert "truncated" not in graph


def test_title_and_files_from_spec_with_and_without_intent(tmp_path):
    directory = write_plan(
        tmp_path,
        waves=[{"id": 1, "depends_on": [], "tasks": ["1.1_a", "1.2_b"]}],
    )
    write_spec(
        directory, "1", "1.1_a",
        "Files that may change: `src/a.py`, tests/a.py\n\nINTENT\nAdd the widget.\n\nEVIDENCE\nmore\n",
    )
    write_spec(
        directory, "1", "1.2_b",
        "\nFiles that may change (create the new ones): src/b.py.\n\nNo intent heading here.\n",
    )
    graph = build_plan_graph(tmp_path, "example")
    tasks = {task["task_ref"]: task for task in graph["waves"][0]["tasks"]}
    assert tasks["1.1_a"]["title"] == "Add the widget."
    assert tasks["1.1_a"]["files"] == ["src/a.py", "tests/a.py"]
    assert tasks["1.2_b"]["title"] == "No intent heading here."
    assert tasks["1.2_b"]["files"] == ["src/b.py"]


def test_title_null_without_intent_or_files_line_and_files_capped(tmp_path):
    files = ", ".join(f"f{i}.py" for i in range(45))
    directory = write_plan(tmp_path, waves=[{"id": 1, "tasks": ["1.1_a", "1.2_b"]}])
    write_spec(directory, "1", "1.1_a", f"Files that may change: {files}\n")
    write_spec(directory, "1", "1.2_b", "Nothing to parse here.\n")
    graph = build_plan_graph(tmp_path, "example")
    tasks = {task["task_ref"]: task for task in graph["waves"][0]["tasks"]}
    assert tasks["1.1_a"]["title"] is None
    assert tasks["1.1_a"]["files"] == [f"f{i}.py" for i in range(40)]
    assert tasks["1.2_b"]["title"] is None
    assert tasks["1.2_b"]["files"] == []


def test_status_defaults_pending_and_is_passed_verbatim(tmp_path):
    directory = write_plan(
        tmp_path,
        waves=[{"id": 1, "tasks": ["1.1_a", "1.2_b", "1.3_c"]}],
        status={"tasks": {
            "1.1_a": {"status": "in_progress"},
            "1.2_b": "blocked",
        }},
    )
    for task_ref in ("1.1_a", "1.2_b", "1.3_c"):
        write_spec(directory, "1", task_ref, "Files that may change: x.py\n")
    graph = build_plan_graph(tmp_path, "example")
    tasks = {task["task_ref"]: task for task in graph["waves"][0]["tasks"]}
    assert tasks["1.1_a"]["status"] == "in_progress"
    assert tasks["1.2_b"]["status"] == "blocked"
    assert tasks["1.3_c"]["status"] == "pending"


def test_attempts_newest_last_and_capped_at_ten(tmp_path):
    write_plan(tmp_path, waves=[{"id": 1, "tasks": ["1.1_a"]}])
    for i in range(12):
        write_attempt(tmp_path, "1.1_a", f"{i:02d}.json", {
            "started_at": i + 1,
            "completed_at": i + 2,
            "status": f"s{i}",
            "halt": {"halt_type": f"h{i}"},
        })
    write_state(tmp_path, "1.1_a", {
        "started_at": 100,
        "completed_at": 101,
        "status": "running",
        "halt": {"status": "blocked"},
    })
    graph = build_plan_graph(tmp_path, "example")
    attempts = graph["waves"][0]["tasks"][0]["attempts"]
    assert len(attempts) == 10
    assert [item["status"] for item in attempts] == [f"s{i}" for i in range(3, 12)] + ["running"]
    assert attempts[-1]["halt_type"] == "blocked"
    assert attempts[0]["started_at"] == 4
    assert set(attempts[0]) == {"started_at", "completed_at", "status", "halt_type"}


def test_missing_plan_file_returns_none_and_unsafe_names(tmp_path):
    assert build_plan_graph(tmp_path, "missing") is None
    for name in ("../example", "/tmp/example", "a/b", "a..b", ".hidden"):
        assert build_plan_graph(tmp_path, name) is None
    directory = write_plan(tmp_path, waves=[{"id": 1, "tasks": ["1.1_a"]}])
    (directory / "plan.yml").write_text("waves: [invalid\n", encoding="utf-8")
    assert build_plan_graph(tmp_path, "example") is None


def test_malformed_optional_files_do_not_raise(tmp_path):
    directory = write_plan(
        tmp_path,
        waves=[{"id": 1, "tasks": ["1.1_a"]}],
        status={"tasks": {"1.1_a": {"status": "completed"}}},
    )
    (directory / "status.json").write_text("not json", encoding="utf-8")
    write_spec(directory, "1", "1.1_a", "Files that may change: a.py\nINTENT\nok\n")
    attempts = tmp_path / ".snodo" / "tasks" / "1.1_a" / "attempts"
    attempts.mkdir(parents=True)
    (attempts / "bad.json").write_text("{broken", encoding="utf-8")
    (attempts / "list.json").write_text("[]", encoding="utf-8")
    (tmp_path / ".snodo" / "tasks" / "1.1_a" / "state.json").write_text("not json", encoding="utf-8")
    graph = build_plan_graph(tmp_path, "example")
    task = graph["waves"][0]["tasks"][0]
    assert task["status"] == "pending"
    assert task["attempts"] == []
    assert task["title"] == "ok"
    assert graph["integration_branch"] is None


def test_malformed_spec_bytes_do_not_raise(tmp_path):
    directory = write_plan(tmp_path, waves=[{"id": 1, "tasks": ["1.1_a"]}])
    wave = directory / "wave_1"
    wave.mkdir()
    (wave / "1.1_a_task.md").write_bytes(b"\xff\xfe\x00bad")
    graph = build_plan_graph(tmp_path, "example")
    task = graph["waves"][0]["tasks"][0]
    assert task["title"] is None
    assert task["files"] == []


def test_intent_capped_at_two_thousand_with_marker(tmp_path):
    write_plan(tmp_path, intent="x" * 2500)
    graph = build_plan_graph(tmp_path, "example")
    assert len(graph["intent"]) == 2000
    assert graph["intent"].endswith("… [truncated]")
    assert graph["intent"].startswith("x" * 100)


def test_validator_outcomes_merged_by_id_from_patched_modules(tmp_path, monkeypatch):
    write_plan(
        tmp_path,
        intent_ref="int_123abc",
        waves=[{"id": 1, "tasks": ["1.1_a"]}],
    )
    monkeypatch.setattr(plan_graph_validators, "validators_for_task", lambda *args: (
        "j_abc",
        [
            {"id": "security", "category": "security", "model": "m1", "decided_by": "jev", "probability": 0.8},
            {"id": "quality", "category": "quality", "model": "m2", "decided_by": "default", "probability": None},
        ],
    ))
    monkeypatch.setattr(plan_graph_delivery, "delivery_for_task", lambda *args: {
        "merge_sha": "deadbeef",
        "coder": "coder-model",
        "outcomes": {"security": "pass", "architecture": "warn"},
    })
    graph = build_plan_graph(tmp_path, "example")
    task = graph["waves"][0]["tasks"][0]
    assert graph["intent_ref"] == "int_123abc"
    assert task["job_id"] == "j_abc"
    assert task["merge_sha"] == "deadbeef"
    assert task["coder"] == "coder-model"
    assert task["validators"] == [
        {"id": "security", "category": "security", "model": "m1", "decided_by": "jev",
         "probability": 0.8, "outcome": "pass"},
        {"id": "quality", "category": "quality", "model": "m2", "decided_by": "default",
         "probability": None, "outcome": None},
        {"id": "architecture", "category": None, "model": None, "decided_by": None,
         "probability": None, "outcome": "warn"},
    ]


def test_digest_stable_and_ignores_attempt_timestamps_but_not_status(tmp_path):
    graph = {
        "graph_version": 1,
        "plan_name": "example",
        "waves": [{"wave_id": "1", "depends_on": [], "tasks": [{
            "task_ref": "1.1_a",
            "status": "running",
            "attempts": [
                {"started_at": 10, "completed_at": 20, "status": "done", "halt_type": None},
            ],
        }]}],
    }
    first = plan_graph_digest(graph)
    assert first == plan_graph_digest(graph)
    retimed = json.loads(json.dumps(graph))
    retimed["waves"][0]["tasks"][0]["attempts"][0]["started_at"] = 999
    retimed["waves"][0]["tasks"][0]["attempts"][0]["completed_at"] = 1000
    assert plan_graph_digest(retimed) == first
    changed = json.loads(json.dumps(graph))
    changed["waves"][0]["tasks"][0]["status"] = "completed"
    assert plan_graph_digest(changed) != first


def test_size_guard_reduces_files_then_attempts_and_sets_truncated(tmp_path):
    task_refs = [f"1.{i}_task" for i in range(1, 6)]
    directory = write_plan(tmp_path, waves=[{"id": 1, "tasks": task_refs}])
    long_dir = "d" * 100
    files = ", ".join(f"{long_dir}/f{i}.py" for i in range(40))
    for task_ref in task_refs:
        write_spec(directory, "1", task_ref, f"Files that may change: {files}\n")
        for i in range(10):
            write_attempt(tmp_path, task_ref, f"{i:02d}.json", {
                "started_at": i,
                "completed_at": i + 1,
                "status": "done" * 1000,
                "halt": {"halt_type": "blocker"},
            })
    graph = build_plan_graph(tmp_path, "example")
    assert graph["truncated"] is True
    for task in graph["waves"][0]["tasks"]:
        assert len(task["files"]) == 10
        assert len(task["attempts"]) == 3
        assert [item["started_at"] for item in task["attempts"]] == [7, 8, 9]
    assert len(json.dumps(graph).encode("utf-8")) <= 200_000


def test_builder_never_writes_to_project(tmp_path):
    directory = write_plan(
        tmp_path,
        waves=[{"id": 1, "depends_on": [], "tasks": ["1.1_a"]}],
        status={"tasks": {"1.1_a": "pending"}, "integration": {"branch": "b"}},
    )
    write_spec(directory, "1", "1.1_a", "Files that may change: a.py\n\nINTENT\nDo it.\n")
    write_attempt(tmp_path, "1.1_a", "01.json", {"started_at": 1, "status": "done"})
    write_state(tmp_path, "1.1_a", {"started_at": 2, "status": "completed"})

    def listing():
        return sorted(str(path.relative_to(tmp_path)) for path in tmp_path.rglob("*"))

    before = listing()
    contents_before = {
        str(path.relative_to(tmp_path)): path.read_bytes()
        for path in tmp_path.rglob("*") if path.is_file()
    }
    build_plan_graph(tmp_path, "example", queue="q")
    assert listing() == before
    assert {
        str(path.relative_to(tmp_path)): path.read_bytes()
        for path in tmp_path.rglob("*") if path.is_file()
    } == contents_before
