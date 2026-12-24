from snodo.infrastructure.model_scorer import ModelStats
from snodo.infrastructure.model_selection_shadow import read_records
from snodo.infrastructure.validator_model_shadow import (
    read_validator_history,
    record_validator_shadow,
)


CANDIDATES = ["model-a", "model-b"]
HISTORY = [ModelStats("model-a", 12, 10), ModelStats("model-b", 12, 8)]


def record(tmp_path, *, history=HISTORY, choice="model-a", decided_by="jev",
           sampled=None, temperature=None, jev_argmax=None):
    return record_validator_shadow(
        tmp_path, "subject-1", "validator-1", "quality", CANDIDATES,
        choice, decided_by, 0.8, history,
        jev_probabilities={"model-a": 0.7, "model-b": 0.3},
        jev_confidence=0.7, task_text_length=456,
        sampled=sampled, temperature=temperature, jev_argmax=jev_argmax,
    )


def test_records_scorer_choice_and_subject_without_task_text(tmp_path):
    assert record(tmp_path)
    path = tmp_path / ".snodo/model_selection_shadow.jsonl"
    [row] = read_records(path)
    assert row["activity"] == "validators"
    assert row["subject_id"] == "subject-1:validator-1"
    assert row["scorer_pick"] == "model-a"
    assert row["jev_probabilities"] == {"model-a": 0.7, "model-b": 0.3}
    assert row["jev_confidence"] == 0.7
    assert row["task_text_length"] == 456
    assert row["agreement"] == "agree"
    assert not {"sampled", "temperature", "jev_argmax"} & row.keys()
    assert "secret task text" not in path.read_text()


def test_records_abstention_reason_and_default_fallback(tmp_path):
    assert record(tmp_path, history=[], decided_by="default")
    [row] = read_records(tmp_path / ".snodo/model_selection_shadow.jsonl")
    assert row["jev_decided_by"] == "default"
    assert row["agreement"] == "no_jev"
    assert row["scorer_abstained"] is True
    assert row["scorer_reason"] == "No statistics for model 'model-a'"


def test_history_read_failure_returns_empty(monkeypatch, tmp_path):
    def fail(*args, **kwargs):
        raise RuntimeError("failed")

    monkeypatch.setattr("snodo.infrastructure.model_history.get_model_history", fail)
    assert read_validator_history(tmp_path, CANDIDATES) == []


def test_write_failure_returns_false(tmp_path):
    blocker = tmp_path / ".snodo"
    blocker.mkdir()
    (blocker / "model_selection_shadow.jsonl").mkdir()
    assert record(tmp_path) is False

def test_records_sampling_fields_and_agreement_with_argmax(tmp_path):
    assert record(tmp_path, choice="model-b", sampled=True, temperature=0.6,
                  jev_argmax="model-a")
    [row] = read_records(tmp_path / ".snodo/model_selection_shadow.jsonl")
    assert row["jev_pick"] == "model-b"
    assert row["sampled"] is True
    assert row["temperature"] == 0.6
    assert row["jev_argmax"] == "model-a"
    assert row["agreement"] == "agree"

