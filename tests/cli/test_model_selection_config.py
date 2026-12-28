import pytest
import yaml
from pydantic import ValidationError

from snodo.config import ConfigManager
from snodo.compiler.models import ModelSelectionConfig
from snodo.model_selection_config import resolve_model_selection


POLICY = {"selector": "jev", "objective": "balanced", "applied_to": ["recon"], "scorer": "shadow"}


def _setup(tmp_path, config=None, protocol=None):
    root = tmp_path / "project"
    (root / ".snodo").mkdir(parents=True, exist_ok=True)
    manager = ConfigManager(config_dir=tmp_path / "user")
    if config is not None:
        manager.save({"model_selection": config})
    if protocol is not None:
        (root / ".snodo" / "protocol.yml").write_text(yaml.safe_dump({
            "protocol_id": "test", "name": "Test",
            "modes": [{"mode_id": "start", "name": "Start"}],
            "validators": [{"validator_id": "val1", "validator_type": "security"}],
            "initial_mode": "start", "model_selection": protocol,
        }))
    return root, manager


def test_protocol_only(tmp_path):
    policy = {"selector": "jev", "objective": "quality", "applied_to": ["adr"]}
    root, manager = _setup(tmp_path, protocol=policy)
    effective, reason = resolve_model_selection(root, manager)
    assert effective == ModelSelectionConfig(**policy) and reason is None


def test_config_only_returns_model_selection_config(tmp_path):
    root, manager = _setup(tmp_path, config=POLICY)
    effective, reason = resolve_model_selection(root, manager)
    assert isinstance(effective, ModelSelectionConfig)
    assert effective == ModelSelectionConfig(**POLICY) and reason is None


def test_protocol_replaces_config_as_a_whole(tmp_path):
    project = {"selector": "jev", "objective": "cost"}
    root, manager = _setup(tmp_path, config=POLICY, protocol=project)
    effective, _ = resolve_model_selection(root, manager)
    assert effective.objective == "cost"
    assert effective.applied_to == [] and effective.scorer == "off"


def test_neither_source_returns_none(tmp_path):
    root, manager = _setup(tmp_path)
    assert resolve_model_selection(root, manager) == (None, None)


def test_invalid_user_config_returns_reason_without_raising(tmp_path):
    for invalid, expected in [({"selector": "unknown"}, "selector"), ({**POLICY, "mystery": True}, "mystery")]:
        root, manager = _setup(tmp_path, config=invalid)
        effective, reason = resolve_model_selection(root, manager)
        assert effective is None and expected in reason


def test_missing_or_malformed_protocol_falls_through_to_config(tmp_path):
    root, manager = _setup(tmp_path, config=POLICY)
    assert resolve_model_selection(root, manager)[0] == ModelSelectionConfig(**POLICY)
    (root / ".snodo" / "protocol.yml").write_text("not: [valid")
    assert resolve_model_selection(root, manager)[0] == ModelSelectionConfig(**POLICY)


def test_missing_config_falls_through_to_protocol(tmp_path):
    policy = {"selector": "jev", "applied_to": ["recon"]}
    root, manager = _setup(tmp_path, protocol=policy)
    assert resolve_model_selection(root, manager)[0] == ModelSelectionConfig(**policy)


def test_defaults_for_evidence_and_sampling_keys():
    config = ModelSelectionConfig(selector="jev")
    assert config.temperature == 0.0
    assert config.min_share == 0.0
    assert config.evidence_window_hours == 3


def test_model_is_unset_by_default():
    assert ModelSelectionConfig(selector="jev").model is None


@pytest.mark.parametrize(
    "model",
    ["ocgo/jev-1.16", "snodo-cloud/team/jev-latest", "openrouter/~typesafe/jev-latest"],
)
def test_model_accepts_a_provider_and_a_model_id_with_slashes(model):
    assert ModelSelectionConfig(selector="jev", model=model).model == model


@pytest.mark.parametrize(
    "model",
    ["jev-1.16", "ocgo/", "/jev-1.16", "ocgo/jev 1.16", "ocgo/jev\t1.16", "ocgo/jev\x001"],
)
def test_model_refuses_missing_parts_whitespace_and_control_characters(model):
    with pytest.raises(ValidationError) as exc_info:
        ModelSelectionConfig(selector="jev", model=model)
    assert "<provider>/<model id>" in str(exc_info.value)


@pytest.mark.parametrize(
    "key, accepted, rejected",
    [
        ("temperature", [0, 2], [-0.01, 2.01]),
        ("min_share", [0, 0.5], [-0.01, 0.51]),
        ("evidence_window_hours", [0, 168], [-1, 169]),
    ],
)
def test_new_keys_accept_bounds_and_refuse_out_of_range(key, accepted, rejected):
    for value in accepted:
        assert getattr(ModelSelectionConfig(selector="jev", **{key: value}), key) == value
    for value in rejected:
        with pytest.raises(ValidationError) as exc_info:
            ModelSelectionConfig(selector="jev", **{key: value})
        message = str(exc_info.value)
        assert "greater than or equal" in message or "less than or equal" in message
