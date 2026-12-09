"""Tests for read-only recon rows in the dashboard snapshot."""

import json

from snodo.dashboard.snapshot_recons import build_recon_rows


def _recon(root, name, *, status="complete", created=9_950, completed=9_990,
           agents=None, query="Question", results=None):
    directory = root / ".snodo" / "recons" / name
    directory.mkdir(parents=True)
    (directory / "state.json").write_text(json.dumps({
        "recon_id": name, "query": query, "status": status,
        "created_at": created, "completed_at": completed,
        "pid": 999_999_999, "agents": agents or ["a", "b"],
    }), encoding="utf-8")
    if results is not None:
        (directory / "results.json").write_text(json.dumps(results), encoding="utf-8")


def test_builds_running_and_recent_finished_rows_and_skips_bad_or_old(tmp_path):
    _recon(tmp_path, "running", status="running", created=9_980, completed=None,
           query="First line\nsecond line", results=[{"agent": "a"}])
    _recon(tmp_path, "complete", status="complete", created=9_900, completed=9_990,
           results=[{"agent": "a"}, {"agent": "b"}])
    _recon(tmp_path, "failed", status="failed", created=9_800, completed=9_980)
    _recon(tmp_path, "old", status="complete", created=-100_000, completed=-90_000)
    broken = tmp_path / ".snodo" / "recons" / "broken"
    broken.mkdir()
    (broken / "state.json").write_text("{", encoding="utf-8")

    rows = build_recon_rows(tmp_path, now=10_000)

    assert [row["id"] for row in rows] == ["complete", "running", "failed"]
    assert rows[1] == {
        "id": "running", "query": "First line second line", "status": "running",
        "agent_count": 2, "agents_done": 1, "started_at": 9_980,
        "finished_at": None, "age_seconds": 20.0,
    }
    assert rows[0]["status"] == "complete"
    assert rows[2]["status"] == "failed"


def test_finished_rows_are_newest_first_and_capped_at_ten(tmp_path):
    for index in range(12):
        _recon(tmp_path, f"r{index:02}", completed=9_900 + index)

    rows = build_recon_rows(tmp_path, now=10_000)

    assert len(rows) == 10
    assert [row["id"] for row in rows] == [f"r{index:02}" for index in range(11, 1, -1)]


def test_query_summary_is_limited_to_about_one_hundred_characters(tmp_path):
    _recon(tmp_path, "long", query="q" * 150)

    row = build_recon_rows(tmp_path, now=10_000)[0]

    assert len(row["query"]) == 100
    assert row["query"].endswith("...")
