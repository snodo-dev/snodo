
from snodo.infrastructure.model_scorer import ModelStats, score_models
from snodo.infrastructure.model_selection_shadow import read_records
from snodo.infrastructure.coder_model_shadow import read_coder_history, record_coder_shadow


CANDIDATES = ["model-a", "model-b"]


def test_coder_scorer_abstains_for_unknown_quality_and_selects_with_ten_calls():
    unknown = [ModelStats("model-a", 12, None), ModelStats("model-b", 12, None)]
    result = score_models(unknown, CANDIDATES, "quality")
    assert result.abstained is True
    assert result.pick is None
    assert result.reason == "Quality metric is unknown for a candidate"

    ready = [ModelStats("model-a", 10, 9), ModelStats("model-b", 10, 6)]
    assert score_models(ready, CANDIDATES, "quality").pick == "model-a"
    few = [ModelStats("model-a", 9, 8), ModelStats("model-b", 10, 6)]
    result = score_models(few, CANDIDATES, "quality")
    assert result.abstained is True and result.pick is None


def test_records_coder_decision_with_expected_fields(tmp_path):
    history = [ModelStats("model-a", 12, 10), ModelStats("model-b", 12, 8)]
    assert record_coder_shadow(
        tmp_path, "task-1", "quality", CANDIDATES, "model-a", "jev", 0.8, history,
        jev_probabilities={"model-a": 0.6, "model-b": 0.4},
        jev_confidence=0.6, task_text_length=789,
    )
    [row] = read_records(tmp_path / ".snodo/model_selection_shadow.jsonl")
    assert row["activity"] == "coder"
    assert row["subject_id"] == "task-1"
    assert row["objective"] == "quality"
    assert row["candidates"] == CANDIDATES
    assert row["jev_pick"] == "model-a"
    assert row["jev_decided_by"] == "jev"
    assert row["jev_probability"] == 0.8
    assert row["jev_probabilities"] == {"model-a": 0.6, "model-b": 0.4}
    assert row["jev_confidence"] == 0.6
    assert row["task_text_length"] == 789
    assert row["scorer_pick"] == "model-a"
    assert row["scorer_abstained"] is False
    assert row["scorer_reason"] == ""
    assert row["agreement"] == "agree"


def test_coder_recording_and_read_errors_are_swallowed(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("unavailable")

    monkeypatch.setattr("snodo.infrastructure.model_history.get_model_history", fail)
    assert read_coder_history(tmp_path, CANDIDATES) == []
    blocker = tmp_path / ".snodo"
    blocker.mkdir()
    (blocker / "model_selection_shadow.jsonl").mkdir()
    assert record_coder_shadow(
        tmp_path, "task-1", "quality", CANDIDATES, None, "default", None, []
    ) is False
