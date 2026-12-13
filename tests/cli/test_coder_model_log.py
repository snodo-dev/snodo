from types import SimpleNamespace

import pytest

from snodo.coder_model_selection import (
    format_coder_model_log_line, resolve_coder_model, resolve_coder_model_with_source,
)


class Config:
    def get_coder_model(self):
        return "configured-default"


class Protocol:
    initial_mode = "start"

    def __init__(self, model=None):
        self.mode = SimpleNamespace(coder_config={"model": model} if model else {})

    def get_mode(self, _mode):
        return self.mode


@pytest.mark.parametrize(
    ("cli_model", "pin", "expected_model", "source"),
    [
        ("cli-choice", "pinned-choice", "cli-choice", "cli"),
        (None, "pinned-choice", "pinned-choice", "pinned"),
        (None, None, "configured-default", "default"),
    ],
)
def test_plan_coder_model_log_identifies_choice_source(cli_model, pin, expected_model, source):
    protocol = Protocol(pin)
    model, actual_source = resolve_coder_model_with_source(cli_model, protocol, Config())

    assert resolve_coder_model(cli_model, protocol, Config()) == expected_model
    assert model == expected_model
    assert actual_source == source
    assert format_coder_model_log_line(model, actual_source) == (
        f"coder model: {expected_model} (source: {source})"
    )
