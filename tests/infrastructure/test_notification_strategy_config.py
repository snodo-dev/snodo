"""Validation for the notification delivery strategy setting."""

import importlib.util
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from snodo.config_validation import _NotificationsConfig


@pytest.fixture
def core_notifications_model():
    core_path = Path(__file__).parents[2] / "packages/snodo-core/src/snodo/config_validation.py"
    spec = importlib.util.spec_from_file_location("snodo_core_config_validation", core_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module._NotificationsConfig


@pytest.mark.parametrize("model_name", ["app", "core"])
@pytest.mark.parametrize("strategy", ["all", "first", "backoff", "none"])
def test_delivery_strategy_accepts_allowed_values(model_name, strategy, core_notifications_model):
    model = _NotificationsConfig if model_name == "app" else core_notifications_model
    assert model.model_validate({"delivery_strategy": strategy}).delivery_strategy == strategy


@pytest.mark.parametrize("model_name", ["app", "core"])
def test_delivery_strategy_defaults_to_all(model_name, core_notifications_model):
    model = _NotificationsConfig if model_name == "app" else core_notifications_model
    assert model.model_validate({}).delivery_strategy == "all"


@pytest.mark.parametrize("model_name", ["app", "core"])
@pytest.mark.parametrize("strategy", ["sometimes", 1, None])
def test_delivery_strategy_rejects_invalid_values(model_name, strategy, core_notifications_model):
    model = _NotificationsConfig if model_name == "app" else core_notifications_model
    with pytest.raises(ValidationError):
        model.model_validate({"delivery_strategy": strategy})
