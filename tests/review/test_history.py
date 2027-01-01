"""The review history reads, exports and tidies the review records."""

from snodo.infrastructure import review_runs
from snodo.review import history


def _review(root, minute, **change):
    record = review_runs.start_review_run(
        root, models=["a/one"], now=f"2026-12-01T10:{minute:02d}:00+00:00", **change,
    )
    review_runs.finish_review_run(
        record["id"],
        findings=2,
        models=[{"model": "a/one", "answered": True, "input_tokens": 90, "output_tokens": 10}],
        now=f"2026-12-01T10:{minute:02d}:30+00:00",
    )
    return record["id"]


def test_summary_counts_time_and_tokens(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    _review(tmp_path, 1)
    _review(tmp_path, 2)
    assert history.summarize(tmp_path) == {
        "reviews": 2, "average_seconds": 30.0, "average_tokens": 100,
    }


def test_a_record_can_be_forgotten(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    review_id = _review(tmp_path, 1)
    assert history.forget_review(review_id) is True
    assert history.forget_review(review_id) is False


def test_old_reviews_are_forgotten(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    for minute in range(1, 6):
        _review(tmp_path, minute)
    assert history.forget_old_reviews(tmp_path, keep=3) == 2
    assert len(review_runs.list_review_runs(tmp_path)) == 3


def test_export_shows_the_title(tmp_path, monkeypatch):
    monkeypatch.setenv("SNODO_HOME", str(tmp_path / "home"))
    _review(tmp_path, 1, change={"number": 7, "title": "Faster start"})
    target = history.export_markdown(tmp_path, tmp_path / "history.md")
    assert "| #7 | Faster start | complete | 2 | 100 |" in target.read_text(encoding="utf-8")
    assert target.stat().st_mode & 0o777 == 0o600
