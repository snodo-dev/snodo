"""OpenRouter name handling in the best-effort model check."""

import pytest

from snodo.cli.commands.models_check import _check_opencode_cli_model


@pytest.mark.parametrize(
    "model", ["openrouter/vendor/model", "opencode-cli/openrouter/vendor/model"]
)
def test_check_finds_openrouter_model_by_id_or_full_name(monkeypatch, model):
    class Config:
        def get_providers(self):
            return {"openrouter": object()}

        def provider_key_available(self, provider):
            return True

    monkeypatch.setattr("snodo.config.ConfigManager", Config)
    monkeypatch.setattr(
        "snodo.cli.commands.models_cmd._get_models",
        lambda *args, **kwargs: [{
            "id": "vendor/model", "full_string": "openrouter/vendor/model",
        }],
    )
    assert _check_opencode_cli_model(model).startswith("FOUND")


def test_openrouter_price_and_context_lookup_use_full_name(monkeypatch):
    from snodo.cli.commands.models_support import _lookup_context, _lookup_price

    received = []

    def lookup(name):
        received.append(name)
        return {"input_cost": 1, "output_cost": 2, "context": 32768, "found": True}

    monkeypatch.setattr("snodo.infrastructure.model_catalog.lookup", lookup)
    name = "openrouter/vendor/model"
    assert _lookup_price(name) == ("$1.00", "$2.00")
    assert _lookup_context(name) == "32K"
    assert received == [name, name]
