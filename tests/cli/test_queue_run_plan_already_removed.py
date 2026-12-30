"""Queue run accepts a finished plan that is already off the queue."""

import json
from types import SimpleNamespace

import pytest

from snodo.cli.commands.queue_run_cmd import _run_queue
from snodo.infrastructure.queue_store import QueueError, QueueStore


def _mark_completed(root, plan):
    plan_dir = root / ".snodo" / "plans" / plan
    plan_dir.mkdir(parents=True, exist_ok=True)
    (plan_dir / "plan.yml").write_text(
        "waves:\n  - tasks:\n      - 1.1_work\n"
    )
    (plan_dir / "status.json").write_text(
        json.dumps({"tasks": {"1.1_work": {"status": "completed"}}})
    )


@pytest.mark.parametrize("concurrency", [1, 2])
@pytest.mark.parametrize("taken_off_by", ["list_queues", "remove"])
def test_queue_run_continues_when_successful_plan_was_already_removed(
    tmp_path, concurrency, taken_off_by,
):
    store = QueueStore(tmp_path)
    for plan in ("first", "second", "third"):
        store.add(plan)
    calls = []

    def run_plan(args):
        calls.append(args.plan)
        if args.plan == "first":
            if taken_off_by == "list_queues":
                _mark_completed(tmp_path, "first")
                store.list_queues()
            else:
                store.remove("first")
        return 0

    result = _run_queue(
        store, "default", tmp_path, run_plan, SimpleNamespace,
        ".snodo/protocol.yml", False, True, concurrency,
    )

    assert result == 0
    if concurrency == 1:
        assert calls == ["first", "second", "third"]
    else:
        assert sorted(calls[:2]) == ["first", "second"]
        assert calls[2:] == ["third"]
    assert store.list_queues()["default"] == []


@pytest.mark.parametrize("concurrency", [1, 2])
def test_queue_run_still_fails_when_queue_record_cannot_be_read(tmp_path, concurrency):
    store = QueueStore(tmp_path)
    for plan in ("first", "second"):
        store.add(plan)
    calls = []

    def run_plan(args):
        calls.append(args.plan)
        if args.plan == "first":
            (tmp_path / ".snodo" / "queues.json").write_text("not json")
        return 0

    with pytest.raises(QueueError, match="Cannot read queue record"):
        _run_queue(
            store, "default", tmp_path, run_plan, SimpleNamespace,
            ".snodo/protocol.yml", False, True, concurrency,
        )
    if concurrency == 1:
        assert calls == ["first"]
    else:
        assert sorted(calls) == ["first", "second"]
