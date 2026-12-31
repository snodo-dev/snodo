"""Plan YAML reads reuse kept results across dashboard answers."""

from __future__ import annotations

import builtins
import json
import logging
import os
from pathlib import Path

from snodo.dashboard.providers import DashboardDataProvider
from snodo.infrastructure import plan_yaml


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _plan(
    root: Path,
    name: str,
    tasks: dict[str, str],
    yaml_text: str,
) -> Path:
    directory = root / ".snodo" / "plans" / name
    _write_json(directory / "status.json", {"tasks": tasks})
    (directory / "plan.yml").write_text(yaml_text, encoding="utf-8")
    return directory


def _valid_yaml(intent: str, waves: list[tuple[str, list[str]]]) -> str:
    body = "".join(
        f"  - id: {wave_id}\n    tasks: [{', '.join(tasks)}]\n"
        for wave_id, tasks in waves
    )
    return f"intent: {intent}\nwaves:\n{body}"


def _count_plan_opens(monkeypatch, root: Path, call):
    plans_dir = root / ".snodo" / "plans"
    opened: list[Path] = []
    inside = False
    original_builtin_open = builtins.open
    original_path_open = Path.open

    def is_plan_file(value: object) -> bool:
        try:
            path = Path(value)  # type: ignore[arg-type]
        except TypeError:
            return False
        return plans_dir in path.parents and path.name == "plan.yml"

    def wrapper(original):
        def counted(file, *args, **kwargs):
            nonlocal inside
            record = not inside and is_plan_file(file)
            if record:
                opened.append(Path(file))
                inside = True
            try:
                return original(file, *args, **kwargs)
            finally:
                if record:
                    inside = False
        return counted

    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", wrapper(original_builtin_open))
        patch.setattr(Path, "open", wrapper(original_path_open))
        result = call()
    return len(opened), result


def test_get_plans_reads_each_plan_file_once_then_reuses_unchanged(
    tmp_path: Path, monkeypatch,
) -> None:
    plan_yaml._cache.clear()
    try:
        root = tmp_path / "project"
        for index in range(4):
            _plan(
                root,
                f"plan-{index}",
                {f"task-{index}": "completed"},
                _valid_yaml(f"intent-{index}", [(f"wave-{index}", [f"task-{index}"])]),
            )
        provider = DashboardDataProvider(str(root))

        first_opens, first = _count_plan_opens(monkeypatch, root, provider.get_plans)
        assert first_opens == 4
        assert len(first) == 4
        assert {plan["name"] for plan in first} == {f"plan-{index}" for index in range(4)}

        second_opens, second = _count_plan_opens(monkeypatch, root, provider.get_plans)
        assert second_opens == 0
        assert second == first

        changed_file = root / ".snodo" / "plans" / "plan-2" / "plan.yml"
        changed_file.write_text(
            _valid_yaml("changed", [("wave-a", ["task-2"]), ("wave-b", ["task-b"])]),
            encoding="utf-8",
        )
        stat = changed_file.stat()
        os.utime(changed_file, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

        changed_opens, changed = _count_plan_opens(monkeypatch, root, provider.get_plans)
        assert changed_opens == 1
        changed_row = {plan["name"]: plan for plan in changed}["plan-2"]
        assert changed_row["intent"] == "changed"
        assert [wave["id"] for wave in changed_row["waves"]] == ["wave-a", "wave-b"]
        assert changed_row["tasks"] == {"task-2": "completed", "task-b": "pending"}

        _plan(
            root,
            "added",
            {"added-task": "pending"},
            _valid_yaml("added", [("wave-added", ["added-task"])]),
        )
        added_opens, added = _count_plan_opens(monkeypatch, root, provider.get_plans)
        assert added_opens == 1
        assert "added" in {plan["name"] for plan in added}

        removed_dir = root / ".snodo" / "plans" / "plan-0"
        (removed_dir / "plan.yml").unlink()
        removed_opens, removed = _count_plan_opens(monkeypatch, root, provider.get_plans)
        assert removed_opens == 0
        removed_row = {plan["name"]: plan for plan in removed}["plan-0"]
        assert removed_row["waves"] == []
        assert removed_row["tasks"] == {"task-0": "completed"}
    finally:
        plan_yaml._cache.clear()


def test_broken_empty_and_missing_plan_yaml_keep_their_rows(
    tmp_path: Path, caplog,
) -> None:
    plan_yaml._cache.clear()
    try:
        root = tmp_path / "project"
        _plan(root, "broken", {"b": "in_progress"}, "intent: [unterminated\n")
        _plan(root, "empty", {"e": "done"}, "")
        _plan(
            root,
            "good",
            {"g": "completed"},
            _valid_yaml("good intent", [("wave-g", ["g", "g-todo"])]),
        )
        missing = root / ".snodo" / "plans" / "missing"
        _write_json(missing / "status.json", {"tasks": {"m": "pending"}})

        with caplog.at_level(logging.WARNING, logger="snodo.dashboard.providers"):
            plans = DashboardDataProvider(str(root)).get_plans()

        rows = {plan["name"]: plan for plan in plans}
        assert rows == {
            "broken": {
                "name": "broken", "intent": "", "waves": [],
                "tasks": {"b": "in_progress"},
            },
            "empty": {
                "name": "empty", "intent": "", "waves": [],
                "tasks": {"e": "done"},
            },
            "good": {
                "name": "good",
                "intent": "good intent",
                "waves": [{"id": "wave-g", "depends_on": [], "tasks": ["g", "g-todo"]}],
                "tasks": {"g": "completed", "g-todo": "pending"},
            },
            "missing": {
                "name": "missing", "intent": "", "waves": [],
                "tasks": {"m": "pending"},
            },
        }
        warnings = [
            record.getMessage() for record in caplog.records
            if record.levelno == logging.WARNING
        ]
        assert any("Could not read plan.yml for broken" in message for message in warnings)
        assert not any("Could not read plan.yml for empty" in message for message in warnings)
        assert not any("Could not read plan.yml for missing" in message for message in warnings)
    finally:
        plan_yaml._cache.clear()
