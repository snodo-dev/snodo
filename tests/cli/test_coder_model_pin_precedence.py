from types import SimpleNamespace

import pytest

from snodo.coder_model_selection import resolve_coder_model


class Config:
    def get_coder_model(self):
        return "configured-coder"


class Protocol:
    initial_mode = "start"

    def __init__(self, modes):
        self.modes = modes

    def get_mode(self, mode_id):
        return self.modes.get(mode_id)


@pytest.fixture
def config():
    return Config()


def test_command_line_model_wins_over_mode_pin(config):
    protocol = Protocol({"start": SimpleNamespace(coder_config={"model": "pinned"})})
    assert resolve_coder_model("cli-model", protocol, config) == "cli-model"


def test_mode_pin_wins_over_user_default(config):
    protocol = Protocol({"start": SimpleNamespace(coder_config={"model": "pinned"})})
    assert resolve_coder_model(None, protocol, config) == "pinned"


def test_no_pin_falls_back_to_user_default(config):
    protocol = Protocol({"start": SimpleNamespace(coder_config={})})
    assert resolve_coder_model(None, protocol, config) == "configured-coder"


def test_empty_pin_is_ignored(config):
    protocol = Protocol({"start": SimpleNamespace(coder_config={"model": ""})})
    assert resolve_coder_model(None, protocol, config) == "configured-coder"


def test_unknown_mode_falls_back_to_user_default(config):
    assert resolve_coder_model(None, Protocol({}), config) == "configured-coder"


def test_missing_protocol_falls_back_to_user_default(config):
    assert resolve_coder_model(None, None, config) == "configured-coder"


def test_non_initial_mode_uses_its_own_pin(config):
    protocol = Protocol({
        "start": SimpleNamespace(coder_config={"model": "initial-pin"}),
        "other": SimpleNamespace(coder_config={"model": "other-pin"}),
    })
    assert resolve_coder_model(None, protocol, config, mode="other") == "other-pin"
