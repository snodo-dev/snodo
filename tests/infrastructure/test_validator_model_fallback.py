from pathlib import Path

import yaml

from snodo.infrastructure.validator_model_fallback import (
    NO_MODEL_TESTS,
    _MAX_PROTOCOL_BYTES,
    protocol_validator_types,
    validator_model_label,
)


def write_protocol(root: Path, validators) -> None:
    directory = root / ".snodo"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "protocol.yml").write_text(
        yaml.safe_dump({"validators": validators}), encoding="utf-8"
    )


def test_quality_gets_no_model_tests_even_with_event_model():
    assert validator_model_label("quality", "quality", {"quality": "model-a"}) == NO_MODEL_TESTS
    assert validator_model_label("q", "quality", {}) == NO_MODEL_TESTS
    assert "/" not in NO_MODEL_TESTS


def test_non_quality_gets_event_model():
    assert validator_model_label("security", "security", {"security": "model-a"}) == "model-a"
    assert validator_model_label("adr", None, {"adr": "model-b"}) == "model-b"


def test_label_never_contains_a_slash():
    label = validator_model_label("security", "security", {"security": "provider/family/model"})
    assert label == "model"


def test_missing_or_empty_event_model_returns_none():
    assert validator_model_label("security", "security", {}) is None
    assert validator_model_label("security", "security", {"security": ""}) is None
    assert validator_model_label("security", "security", {"security": None}) is None
    assert validator_model_label("security", "security", {"security": 7}) is None
    assert validator_model_label("security", "security", None) is None


def test_protocol_reader_returns_id_to_type_map(tmp_path):
    write_protocol(tmp_path, [
        {"validator_id": "quality", "validator_type": "quality"},
        {"validator_id": "adr", "validator_type": "architecture"},
        {"validator_id": "ignored", "validator_type": 5},
        {"validator_type": "security"},
        "not-a-dict",
    ])
    assert protocol_validator_types(tmp_path) == {
        "quality": "quality",
        "adr": "architecture",
    }


def test_protocol_reader_returns_empty_dict_for_missing_file(tmp_path):
    assert protocol_validator_types(tmp_path) == {}
    (tmp_path / ".snodo").mkdir()
    assert protocol_validator_types(tmp_path) == {}


def test_protocol_reader_returns_empty_dict_for_oversized_file(tmp_path):
    directory = tmp_path / ".snodo"
    directory.mkdir()
    content = b"# " + b"x" * _MAX_PROTOCOL_BYTES
    (directory / "protocol.yml").write_bytes(content)
    assert protocol_validator_types(tmp_path) == {}


def test_protocol_reader_returns_empty_dict_for_invalid_yaml(tmp_path):
    directory = tmp_path / ".snodo"
    directory.mkdir()
    (directory / "protocol.yml").write_text("validators: [unclosed\n", encoding="utf-8")
    assert protocol_validator_types(tmp_path) == {}
