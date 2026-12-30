"""Validator model evidence is read from the main checkout for task worktrees."""

import json
import subprocess
import sys
import time
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock

import yaml

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task, ValidatorResult
from snodo.validators.runner import run_validators


DEFAULT = "configured/default"
CANDIDATES = [DEFAULT, "candidate/a", "candidate/b"]


def _config():
    return SimpleNamespace(
        max_tokens=100, max_tool_turns=2,
        model_names=lambda: CANDIDATES, model_notes=lambda: {},
    )


def _protocol(path, selection):
    path.write_text(yaml.safe_dump({
        "protocol_id": "test",
        "name": "Test",
        "modes": [{"mode_id": "start", "name": "Start"}],
        "validators": [{"validator_id": "val1", "validator_type": "security"}],
        "initial_mode": "start",
        "model_selection": selection,
    }), encoding="utf-8")


def _repo(root):
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"], cwd=root, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    (root / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial"], cwd=root, check=True)
    return root


def _add_worktree(main, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "worktree", "add", "-q", "--detach", str(target)],
        cwd=main,
        check=True,
    )
    return target


def _write_job_records(main, now):
    history_job = main / ".snodo" / "jobs" / "job-history"
    history_job.mkdir(parents=True, exist_ok=True)
    usage = []
    for index in range(10):
        usage.append({
            "role": "validator:a",
            "model": "candidate/a",
            "outcome": "success",
            "duration_ms": 1000,
            "input_tokens": 10,
            "output_tokens": 100,
            "timestamp": now - 60 - index,
        })
    for index in range(2):
        usage.append({
            "role": "validator:a",
            "model": "candidate/b",
            "outcome": "success",
            "duration_ms": 2000,
            "input_tokens": 20,
            "output_tokens": 200,
            "timestamp": now - 120 - index,
        })
    (history_job / "state.json").write_text(
        json.dumps({"usage": usage}), encoding="utf-8"
    )

    live_job = main / ".snodo" / "jobs" / "job-live"
    live_job.mkdir(parents=True, exist_ok=True)
    (live_job / "inflight.json").write_text(json.dumps({
        "live-call": {
            "role": "coder",
            "model": "candidate/b",
            "task_ref": "1.1",
            "started_at": now - 10,
        },
    }), encoding="utf-8")


def test_worktree_selection_reads_evidence_from_main_checkout(monkeypatch, tmp_path):
    main = _repo(tmp_path / "main")
    worktree = _add_worktree(main, tmp_path / "task-worktree")
    now = time.time()
    _write_job_records(main, now)

    # The task protocol must win over the main checkout's policy.
    _protocol(main / ".snodo" / "protocol.yml", {
        "selector": "jev",
        "objective": "cost",
        "applied_to": ["validators"],
        "scorer": "off",
    })
    (worktree / ".snodo").mkdir()
    _protocol(worktree / ".snodo" / "protocol.yml", {
        "selector": "jev",
        "objective": "quality",
        "applied_to": ["validators"],
        "scorer": "shadow",
        "temperature": 1.0,
        "min_share": 0.3,
        "evidence_window_hours": 3,
    })

    captured = {}
    floors_seen = []

    def chooser(candidates, objective, text, descriptions=None, **kwargs):
        validator_id = text.split("Validator criteria (", 1)[1].split(")", 1)[0]
        captured[validator_id] = dict(descriptions)
        return SimpleNamespace(
            model="candidate/a",
            decided_by="jev",
            probability=0.6,
            probabilities={
                "candidate/a": 0.6,
                "candidate/b": 0.3,
                DEFAULT: 0.1,
            },
            confidence=0.8,
        )

    def sampler(choice, candidates, temperature, floors, rng):
        floors_seen.append(dict(floors))
        return "candidate/a", SimpleNamespace(
            sampled=True,
            temperature=temperature,
            probability=choice.probability,
            top_model=choice.model,
        )

    module = ModuleType("snodo_validator_tool_jev.selector")
    module.choose_model = chooser
    module.sample_choice = sampler
    monkeypatch.setitem(sys.modules, "snodo_validator_tool_jev.selector", module)
    monkeypatch.setattr(
        "snodo.infrastructure.model_catalog.describe",
        lambda model: f"catalog {model}",
    )

    def dispatch(v, ctx, reg):
        return ValidatorResult(
            validator_id=v.validator_id, severity="pass", justification="ok",
        )

    run_validators(
        MagicMock(),
        [Validator(
            validator_id="a", validator_type="x", criteria=["criterion"],
        )],
        Task(id="task", spec="task spec", root_spec="root spec"),
        default_model=DEFAULT,
        validator_config=_config(),
        workspace_mcp=SimpleNamespace(project_root=worktree),
        dispatch_fn=dispatch,
    )

    descriptions = captured["a"]
    assert "Last 3h: 10 calls" in descriptions["candidate/a"]
    assert "Last 3h: 2 calls" in descriptions["candidate/b"]
    assert descriptions["candidate/b"].startswith("Now: 1 call in flight.")
    assert descriptions[DEFAULT].startswith("Now: no calls in flight.")

    assert len(floors_seen) == 1
    assert floors_seen[0] == {DEFAULT: 0.3, "candidate/b": 0.3}
    assert "candidate/a" not in floors_seen[0]

    shadow_path = main / ".snodo" / "model_selection_shadow.jsonl"
    assert shadow_path.is_file()
    records = [
        json.loads(line)
        for line in shadow_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert any(
        record["activity"] == "validators"
        and record["subject_id"] == "task:a"
        and record["jev_pick"] == "candidate/a"
        for record in records
    )
    assert not (worktree / ".snodo" / "model_selection_shadow.jsonl").exists()
