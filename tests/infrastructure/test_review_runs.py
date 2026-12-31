"""The store for running and finished review records (ADR 082 amendment)."""

from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime, timedelta

import pytest

from snodo.infrastructure import review_runs
from snodo.infrastructure.review_runs import (
    MAX_RECORDS,
    finish_review_run,
    list_review_runs,
    start_review_run,
    update_review_run,
)


@pytest.fixture
def home(tmp_path, monkeypatch):
    directory = tmp_path / "snodo-home"
    monkeypatch.setattr(review_runs, "resolve_home", lambda: directory)
    return directory


@pytest.fixture
def repo(tmp_path):
    directory = tmp_path / "repository"
    directory.mkdir()
    return directory


def test_record_lives_in_the_snodo_home_and_leaves_the_repository_as_it_was(
    home, repo, monkeypatch,
):
    monkeypatch.setenv("CI", "true")
    now = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)

    record = start_review_run(
        repo,
        base="a" * 40,
        head="b" * 40,
        models=["model-a", "model-b"],
        now=now,
    )

    assert record["id"].startswith("review_")
    assert record["status"] == "running"
    assert record["project"] == str(repo.resolve())
    assert record["base"] == "aaaaaaa"
    assert record["head"] == "bbbbbbb"
    assert record["pid"] == os.getpid()
    assert record["ci"] is True
    assert record["started_at"] == "2026-12-31T10:00:00+00:00"
    assert [model["model"] for model in record["models"]] == ["model-a", "model-b"]
    assert [model["steps"] for model in record["models"]] == [0, 0]
    assert [model["answered"] for model in record["models"]] == [False, False]

    path = home / "reviews" / f"{record['id']}.json"
    assert path.is_file()
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["id"] == record["id"]
    assert not (repo / ".snodo").exists()
    assert list(repo.iterdir()) == []


def test_record_with_pull_request_and_ci_on_a_computer(home, repo, monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    now = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)

    record = start_review_run(repo, pull_request=2640, models=["model-a"], now=now)

    assert record["pull_request"] == 2640
    assert record["ci"] is False
    assert "base" not in record
    assert "head" not in record


def test_models_progress_and_end_status_show_complete_and_failed(home, repo):
    started = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    running = start_review_run(
        repo, base="1111111", head="2222222", models=["model-a", "model-b"],
        now=started,
    )

    updated = update_review_run(
        running["id"],
        models=[
            {"model": "model-a", "steps": 3, "answered": False},
            {"model": "model-b", "steps": 2, "answered": False},
        ],
    )
    assert updated["status"] == "running"
    assert [model["steps"] for model in updated["models"]] == [3, 2]

    completed = finish_review_run(
        running["id"],
        status="complete",
        findings=4,
        models=[
            {
                "model": "model-a", "steps": 5, "answered": True,
                "input_tokens": 120, "output_tokens": 30,
            },
            {
                "model": "model-b", "steps": 4, "answered": False,
                "input_tokens": 90, "output_tokens": 0,
            },
        ],
        now=started + timedelta(minutes=2),
    )
    assert completed["status"] == "complete"
    assert completed["findings"] == 4
    assert completed["ended_at"] == "2026-12-31T10:02:00+00:00"
    assert completed["models"][0]["steps"] == 5
    assert completed["models"][0]["answered"] is True
    assert completed["models"][0]["input_tokens"] == 120
    assert completed["models"][0]["output_tokens"] == 30
    assert completed["models"][1]["answered"] is False

    other = start_review_run(repo, base="1111111", head="3333333", models=["m"], now=started)
    failed = finish_review_run(
        other["id"], status="failed", findings=0, now=started + timedelta(minutes=3)
    )
    assert failed["status"] == "failed"
    assert failed["findings"] == 0


def test_one_repository_lists_newest_first_and_dead_running_records_are_left_out(
    home, repo, tmp_path, monkeypatch,
):
    other_repo = tmp_path / "other-repository"
    other_repo.mkdir()
    first = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    start_review_run(repo, base="a", head="b", models=["m1"], now=first)
    second = start_review_run(
        repo, base="a", head="c", models=["m2"], now=first + timedelta(minutes=1)
    )
    other = start_review_run(
        other_repo, base="x", head="y", models=["m3"], now=first + timedelta(minutes=2)
    )

    listed = list_review_runs(repo)
    assert [record["id"] for record in listed] == [second["id"], _first_id(home, repo, first)]

    other_listed = list_review_runs(other_repo)
    assert [record["id"] for record in other_listed] == [other["id"]]
    assert second["id"] not in {record["id"] for record in other_listed}

    dead_id = finish_review_run(second["id"], status="complete", findings=1)["id"]
    dead = start_review_run(repo, base="a", head="d", models=["m4"], now=first + timedelta(minutes=3))
    path = home / "reviews" / f"{dead['id']}.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["pid"] = 424242
    path.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setattr(review_runs, "pid_alive", lambda pid: pid != 424242)

    ids = [record["id"] for record in list_review_runs(repo)]
    assert dead["id"] not in ids
    assert dead_id in ids


def _first_id(home, repo, now):
    for record in list_review_runs(repo):
        if record["started_at"] == "2026-12-31T10:00:00+00:00":
            return record["id"]
    raise AssertionError("first record missing")


def test_records_ended_more_than_seven_days_ago_are_removed_and_at_most_200_are_kept(
    home, repo,
):
    now = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    directory = home / "reviews"
    directory.mkdir(parents=True)
    old = {
        "id": "review_old000000001",
        "project": str(repo.resolve()),
        "models": [],
        "pid": 1,
        "started_at": (now - timedelta(days=9)).isoformat(),
        "ended_at": (now - timedelta(days=8)).isoformat(),
        "ci": False,
        "status": "complete",
        "findings": 0,
    }
    recent = {
        **old,
        "id": "review_recent000001",
        "started_at": (now - timedelta(days=2)).isoformat(),
        "ended_at": (now - timedelta(days=1)).isoformat(),
    }
    (directory / f"{old['id']}.json").write_text(json.dumps(old), encoding="utf-8")
    (directory / f"{recent['id']}.json").write_text(json.dumps(recent), encoding="utf-8")

    fresh = start_review_run(repo, base="a", head="b", models=["m"], now=now)

    ids = {path.stem for path in directory.glob("*.json")}
    assert old["id"] not in ids
    assert recent["id"] in ids
    assert fresh["id"] in ids

    for index in range(MAX_RECORDS + 2):
        start_review_run(
            repo,
            base="a",
            head="b",
            models=["m"],
            now=now + timedelta(seconds=index + 1),
        )
    remaining = directory.glob("*.json")
    assert len(list(remaining)) == MAX_RECORDS


def test_record_never_holds_question_diff_file_names_title_findings_errors_or_keys(
    home, repo,
):
    now = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    secrets = {
        "question": "SECRET_QUESTION_TEXT",
        "diff": "SECRET_DIFF_TEXT",
        "files": ["SECRET_FILE_NAME.py"],
        "title": "SECRET_PR_TITLE",
        "finding": "SECRET_FINDING_TEXT",
        "error": "SECRET_ERROR_TEXT",
        "key": "SECRET_API_KEY",
    }
    model = {
        "model": "model-a",
        "steps": 1,
        "answered": True,
        "input_tokens": 10,
        "output_tokens": 2,
        "text": "SECRET_ANSWER_TEXT",
        "file": "SECRET_FILE_NAME.py",
        **secrets,
    }
    record = start_review_run(
        repo,
        base="a",
        head="b",
        models=[model],
        now=now,
    )
    update_review_run(record["id"], models=[model])
    finished = finish_review_run(
        record["id"], status="complete", findings=1, now=now + timedelta(seconds=5),
    )
    serialized = json.dumps(finished)
    for value in (
        *secrets.values(),
        "SECRET_ANSWER_TEXT",
    ):
        text = value if isinstance(value, str) else value[0]
        assert text not in serialized
    path = home / "reviews" / f"{record['id']}.json"
    raw = path.read_text(encoding="utf-8")
    for value in (*secrets.values(), "SECRET_ANSWER_TEXT"):
        text = value if isinstance(value, str) else value[0]
        assert text not in raw


def test_an_unknown_argument_is_a_normal_python_error(home, repo):
    record = start_review_run(repo, base="a", head="b", models=["m"])
    with pytest.raises(TypeError):
        start_review_run(repo, question="SECRET_QUESTION_TEXT")
    with pytest.raises(TypeError):
        update_review_run(record["id"], model_runs=[])
    with pytest.raises(TypeError):
        finish_review_run(record["id"], outcome="complete")
    with pytest.raises(TypeError):
        list_review_runs(repo, repository=repo)
    assert record["id"].startswith("review_")


def test_a_record_written_before_this_change_is_read(home, repo):
    now = datetime(2026, 12, 31, 10, 0, tzinfo=UTC)
    directory = home / "reviews"
    directory.mkdir(parents=True)
    old = {
        "id": "review_before000001",
        "project": str(repo.resolve()),
        "base": "aaaaaaa",
        "head": "bbbbbbb",
        "pull_request": 2640,
        "models": [
            {
                "model": "model-a",
                "steps": 2,
                "answered": True,
                "input_tokens": 10,
                "output_tokens": 3,
            }
        ],
        "pid": 1,
        "started_at": now.isoformat(),
        "ended_at": (now + timedelta(minutes=1)).isoformat(),
        "ci": False,
        "status": "complete",
        "findings": 2,
    }
    path = directory / f"{old['id']}.json"
    path.write_text(json.dumps(old), encoding="utf-8")

    listed = list_review_runs(repo)

    assert len(listed) == 1
    record = listed[0]
    assert record["id"] == old["id"]
    assert record["project"] == old["project"]
    assert record["base"] == "aaaaaaa"
    assert record["head"] == "bbbbbbb"
    assert record["pull_request"] == 2640
    assert record["models"] == old["models"]
    assert record["pid"] == 1
    assert record["started_at"] == "2026-12-31T10:00:00+00:00"
    assert record["ended_at"] == "2026-12-31T10:01:00+00:00"
    assert record["ci"] is False
    assert record["status"] == "complete"
    assert record["findings"] == 2


def test_running_review_runs_returns_only_the_running_ones(home, repo):
    running = start_review_run(repo, base="a", head="b", models=["m1"])
    done = start_review_run(repo, base="a", head="c", models=["m2"])
    finish_review_run(done["id"], status="complete", findings=0)

    assert [record["id"] for record in review_runs.running_review_runs(repo)] == [
        running["id"]
    ]


def test_an_unwritable_home_never_stops_a_review(home, repo, tmp_path, monkeypatch):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("occupied", encoding="utf-8")
    monkeypatch.setattr(review_runs, "resolve_home", lambda: blocker)

    record = start_review_run(repo, base="a", head="b", models=["m"])
    assert record["id"].startswith("review_")
    update_review_run(record["id"], models=[{"model": "m", "steps": 1}])
    finish_review_run(record["id"], status="failed", findings=0)
    assert list_review_runs(repo) == []
    assert not (repo / ".snodo").exists()


def test_files_and_folder_are_readable_by_their_owner_only(home, repo):
    record = start_review_run(repo, base="a", head="b", models=["m"])
    directory = home / "reviews"
    path = directory / f"{record['id']}.json"
    assert stat.S_IMODE(directory.stat().st_mode) & 0o077 == 0
    assert stat.S_IMODE(path.stat().st_mode) & 0o077 == 0


def test_two_reviews_at_the_same_time_do_not_disturb_each_other(home, repo):
    first = start_review_run(repo, base="a", head="b", models=["m1"])
    second = start_review_run(repo, base="a", head="c", models=["m2"])
    update_review_run(first["id"], models=[{"model": "m1", "steps": 4, "answered": True}])
    update_review_run(second["id"], models=[{"model": "m2", "steps": 1, "answered": False}])

    listed = {record["id"]: record for record in list_review_runs(repo)}
    assert set(listed) == {first["id"], second["id"]}
    assert listed[first["id"]]["models"][0]["steps"] == 4
    assert listed[second["id"]]["models"][0]["steps"] == 1
