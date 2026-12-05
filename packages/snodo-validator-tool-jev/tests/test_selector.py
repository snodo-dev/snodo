import httpx
import pytest

from snodo_validator_tool_jev.selector import choose_model


class Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


def test_jev_choice_and_probability(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "private-key")
    captured = {}

    def post(url, **kwargs):
        captured.update(url=url, **kwargs)
        return Response({"answers": {"model": {"choice": "b", "probabilities": {"a": 0.2, "b": 0.8}}}})

    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", post)
    choice = choose_model(["a", "b"], "quality", "task details")
    assert (choice.model, choice.decided_by, choice.probability, choice.reason) == ("b", "jev", 0.8, "")
    assert choice.probabilities == {"a": 0.2, "b": 0.8}
    assert choice.confidence is None
    assert captured["json"]["questions"]["model"]["criteria"] == {"a": "a", "b": "b"}
    assert "highest-quality" in captured["json"]["questions"]["model"]["instructions"]


def test_jev_confidence_is_kept(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "private-key")
    payload = {"answers": {"model": {
        "choice": "b", "probabilities": {"b": 0.8}, "confidence": 0.23,
    }}}
    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", lambda *a, **k: Response(payload))

    choice = choose_model(["a", "b"], "quality", "task")

    assert choice.model == "b"
    assert choice.confidence == 0.23


@pytest.mark.parametrize("confidence", [True, "0.23\ninjected", {}, float("nan"), float("inf")])
def test_invalid_jev_confidence_is_empty(monkeypatch, confidence):
    monkeypatch.setenv("TYPESAFE_API_KEY", "private-key")
    payload = {"answers": {"model": {
        "choice": "b", "probabilities": {"b": 0.8}, "confidence": confidence,
    }}}
    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", lambda *a, **k: Response(payload))

    choice = choose_model(["a", "b"], "quality", "task")

    assert choice.model == "b"
    assert choice.confidence is None


def test_invalid_non_winner_probabilities_are_dropped(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "private-key")
    payload = {"answers": {"model": {"choice": "b", "probabilities": {
        "a": "not-a-number", "b": 0.8, "missing": None, "boolean": True,
    }}}}
    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", lambda *a, **k: Response(payload))

    choice = choose_model(["a", "b"], "quality", "task")

    assert (choice.model, choice.decided_by, choice.probability, choice.reason) == ("b", "jev", 0.8, "")
    assert choice.probabilities == {"b": 0.8}


def test_descriptions_are_added_only_for_candidates_and_capped(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "private-key")
    captured = {}

    def post(url, **kwargs):
        captured.update(kwargs)
        return Response({"answers": {"model": {"choice": "b", "probabilities": {"b": 0.8}}}})

    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", post)
    descriptions = {
        "a": "A custom model for structured reasoning.",
        "b": "b" * 600,
        "not-a-candidate": "Ignored description.",
    }
    choice = choose_model(["a", "b"], "quality", "task", descriptions=descriptions)

    assert choice.model == "b"
    criteria = captured["json"]["questions"]["model"]["criteria"]
    assert criteria["a"] == "a: A custom model for structured reasoning."
    assert criteria["b"] == "b: " + "b" * 500
    assert len(criteria["b"]) == len("b: ") + 500
    assert set(criteria) == {"a", "b"}


@pytest.mark.parametrize("failure", ["missing", "timeout", "http", "malformed", "unknown"])
def test_failures_fall_back_once_without_leaking_key(monkeypatch, failure):
    from snodo.config import ConfigManager

    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {})
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    if failure != "missing":
        monkeypatch.setenv("TYPESAFE_API_KEY", "private-key")

        def post(*args, **kwargs):
            if failure == "timeout":
                raise httpx.TimeoutException("private-key")
            if failure == "http":
                request = httpx.Request("POST", "https://example.test")
                raise httpx.HTTPStatusError("private-key", request=request, response=httpx.Response(503, request=request))
            payload = {"answers": {"model": {"choice": "not-a-candidate", "probabilities": {"not-a-candidate": 0.9}}}}
            if failure == "malformed":
                payload = {"answers": []}
            return Response(payload)

        monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", post)
    warnings = []
    choice = choose_model(["first", "second"], "balanced", "task", warn=warnings.append)
    assert choice.model == "first" and choice.decided_by == "default" and choice.probability is None
    assert choice.reason and len(warnings) == 1
    assert choice.probabilities is None
    assert "private-key" not in warnings[0]
    assert "first configured model is used" in warnings[0]


def test_single_candidate_and_deduplication(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "secret")
    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", lambda *a, **k: pytest.fail("HTTP called"))
    choice = choose_model(["only", "only"], "cost", "task")
    assert choice.model == "only" and choice.decided_by == "default"
    assert choice.probabilities is None


def test_empty_candidates_raise():
    with pytest.raises(ValueError):
        choose_model([], "quality", "task")


@pytest.mark.parametrize("provider_name", ["typesafe", "jev"])
def test_provider_config_supplies_key_and_endpoint(monkeypatch, provider_name):
    from types import SimpleNamespace
    from snodo.config import ConfigManager

    provider = SimpleNamespace(api_key="@keys/typesafe.key", api_key_ref="", api_key_env="", base_url="https://custom.test/v1")
    providers = {provider_name: provider}
    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: providers)
    monkeypatch.setattr(ConfigManager, "resolve_provider_key", staticmethod(lambda name, pc: "configured-secret"))
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    captured = {}
    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", lambda url, **kwargs: (captured.update(url=url, kwargs=kwargs) or Response({"answers": {"model": {"choice": "b", "probabilities": {"b": 1}}}})))
    assert choose_model(["a", "b"], "quality", "task").model == "b"
    assert captured["url"] == "https://custom.test/v1/v1/systemone"
    assert captured["kwargs"]["headers"]["Authorization"] == "Bearer configured-secret"


def test_key_precedence_explicit_provider_environment(monkeypatch):
    from types import SimpleNamespace
    from snodo.config import ConfigManager

    provider = SimpleNamespace(api_key="configured", api_key_ref="", api_key_env="", base_url="")
    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {"typesafe": provider})
    monkeypatch.setattr(ConfigManager, "resolve_provider_key", staticmethod(lambda name, pc: "provider-secret"))
    monkeypatch.setenv("TYPESAFE_API_KEY", "environment-secret")
    captured = {}

    def post(url, **kwargs):
        captured.update(kwargs)
        return Response({"answers": {"model": {"choice": "b", "probabilities": {"b": 1}}}})

    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", post)
    choose_model(["a", "b"], "quality", "task", api_key="explicit-secret")
    assert captured["headers"]["Authorization"] == "Bearer explicit-secret"
    captured.clear()
    choose_model(["a", "b"], "quality", "task")
    assert captured["headers"]["Authorization"] == "Bearer provider-secret"


def test_environment_fallback_when_provider_missing(monkeypatch):
    from snodo.config import ConfigManager

    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {})
    monkeypatch.setenv("TYPESAFE_API_KEY", "environment-secret")
    captured = {}
    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", lambda url, **kwargs: (captured.update(kwargs) or Response({"answers": {"model": {"choice": "b", "probabilities": {"b": 1}}}})))
    choose_model(["a", "b"], "quality", "task")
    assert captured["headers"]["Authorization"] == "Bearer environment-secret"


def test_unresolvable_provider_warns_without_leaking_secret(monkeypatch):
    from types import SimpleNamespace
    from snodo.config import ConfigError, ConfigManager

    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {"typesafe": SimpleNamespace(api_key="@keys/typesafe.key", api_key_ref="", api_key_env="", base_url="")})
    monkeypatch.setattr(ConfigManager, "resolve_provider_key", lambda *args: (_ for _ in ()).throw(ConfigError("private-secret")))
    monkeypatch.setenv("TYPESAFE_API_KEY", "environment-secret")
    warnings = []
    result = choose_model(["first", "second"], "quality", "task", warn=warnings.append)
    assert result.model == "first" and result.decided_by == "default"
    assert "typesafe" in warnings[0]
    assert "private-secret" not in warnings[0] and "environment-secret" not in warnings[0]
