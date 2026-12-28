import random

import httpx
import pytest

from snodo_validator_tool_jev.selector import (
    ModelChoice,
    choose_model,
    sample_choice,
)


def _rng(seed):
    return random.Random(seed)  # noqa: S311 — deterministic sampling tests, not security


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


def _choice(model="a", probabilities=None, decided_by="jev", probability=0.5):
    if probabilities is not None and probability == 0.5:
        probability = probabilities.get(model)
    return ModelChoice(model, decided_by, probability, "", probabilities)


def test_temperature_zero_returns_top_pick_unchanged_and_not_sampled():
    choice = _choice("a", {"a": 0.6, "b": 0.4})
    model, info = sample_choice(choice, ["a", "b"], 0, None, _rng(1))
    assert model == "a"
    assert info.sampled is False
    assert info.temperature == 0
    assert info.probability == 0.6
    assert info.top_model == "a"


@pytest.mark.parametrize("temperature", [None, 0.0, -1.0])
def test_none_or_non_positive_temperature_passes_through(temperature):
    choice = _choice("b", {"a": 0.6, "b": 0.4})
    model, info = sample_choice(choice, ["a", "b"], temperature, None, _rng(1))
    if temperature is None:
        assert model == "b"
        assert info.probability == 0.4
    else:
        assert model == "a"
        assert info.probability == 0.6
    assert info.sampled is False
    assert info.top_model == "a"


def test_none_temperature_passes_through():
    choice = _choice("b", {"a": 0.6, "b": 0.4})
    model, info = sample_choice(choice, ["a", "b"], None, None, _rng(1))
    assert model == "b"
    assert info.sampled is False
    assert info.probability == 0.4
    assert info.top_model == "a"


def test_non_positive_temperature_returns_top_pick():
    choice = _choice("b", {"a": 0.6, "b": 0.4})
    model, info = sample_choice(choice, ["a", "b"], 0.0, None, _rng(1))
    assert model == "a"
    assert info.sampled is False
    assert info.probability == 0.6
    assert info.top_model == "a"


def test_choice_without_probabilities_passes_through():
    choice = ModelChoice("a", "jev", None, "")
    model, info = sample_choice(choice, ["a", "b"], 1.0, None, _rng(1))
    assert model == "a"
    assert info.sampled is False
    assert info.top_model == "a"


def test_default_decided_choice_passes_through():
    choice = _choice("a", {"a": 0.1, "b": 0.9}, decided_by="default")
    model, info = sample_choice(choice, ["a", "b"], 1.0, None, _rng(1))
    assert model == "a"
    assert info.sampled is False
    assert info.top_model == "b"


def test_seeded_generator_gives_fixed_result():
    choice = _choice("a", {"a": 0.5, "b": 0.3, "c": 0.2})
    rng = _rng(123)
    sequence = [sample_choice(choice, ["a", "b", "c"], 1.0, None, rng)[0] for _ in range(20)]
    again = _rng(123)
    repeated = [sample_choice(choice, ["a", "b", "c"], 1.0, None, again)[0] for _ in range(20)]
    first, _ = sample_choice(choice, ["a", "b", "c"], 1.0, None, _rng(123))
    assert sequence == repeated
    assert first == sequence[0]


def _shares(choice, candidates, temperature, floors, draws=6000, seed=7):
    rng = _rng(seed)
    counts = {candidate: 0 for candidate in candidates}
    for _ in range(draws):
        model, info = sample_choice(choice, candidates, temperature, floors, rng)
        assert model in candidates
        assert info.sampled
        counts[model] += 1
    return {candidate: count / draws for candidate, count in counts.items()}


def test_temperature_one_follows_jev_probabilities():
    probabilities = {"a": 0.5, "b": 0.3, "c": 0.2}
    shares = _shares(_choice("a", probabilities), list(probabilities), 1.0, None)
    for candidate, expected in probabilities.items():
        assert abs(shares[candidate] - expected) < 0.025


def test_low_temperature_sharpens_and_high_temperature_flattens():
    choice = _choice("a", {"a": 0.5, "b": 0.3, "c": 0.2})
    cold = _shares(choice, ["a", "b", "c"], 0.2, None, draws=3000)
    warm = _shares(choice, ["a", "b", "c"], 1.0, None, draws=3000)
    hot = _shares(choice, ["a", "b", "c"], 5.0, None, draws=3000)
    assert cold["a"] > warm["a"] > hot["a"] > 0.30
    assert cold["a"] > 0.85
    assert max(hot.values()) - min(hot.values()) < max(warm.values()) - min(warm.values())


def test_floors_lift_thin_candidate_to_minimum_share():
    choice = _choice("a", {"a": 0.9, "b": 0.1})
    rng = _rng(5)
    floor = 0.3
    b_draws = 0
    for _ in range(5000):
        model, info = sample_choice(choice, ["a", "b"], 1.0, {"b": floor}, rng)
        if model == "b":
            b_draws += 1
            assert abs(info.probability - floor) < 1e-9
    assert abs(b_draws / 5000 - floor) < 0.025
    empty = _shares(choice, ["a", "b"], 1.0, {}, draws=2000)
    assert abs(empty["b"] - 0.1) < 0.025


def test_result_never_falls_outside_candidates():
    choice = _choice("a", {"a": 0.4, "b": 0.3, "c": 0.2, "outside": 0.1})
    rng = _rng(11)
    for _ in range(1000):
        model, _ = sample_choice(choice, ["a", "b"], 1.0, {"b": 0.4}, rng)
        assert model in {"a", "b"}


def test_zero_weights_fall_back_to_top_pick():
    choice = _choice("a", {"a": 0.0, "b": 0.0})
    model, info = sample_choice(choice, ["a", "b"], 1.0, None, _rng(1))
    assert model == "a"
    assert info.sampled is False
    assert info.top_model == "a"
    assert info.probability is None


def test_probabilities_without_matching_candidates_fall_back_inside_candidates():
    choice = _choice("c", {"c": 0.9, "other": 0.1})
    model, info = sample_choice(choice, ["a", "b"], 1.0, None, _rng(1))
    assert model == "a"
    assert info.sampled is False


def test_named_provider_uses_its_address_model_key_and_headers(monkeypatch):
    from types import SimpleNamespace

    endpoint = SimpleNamespace(
        address="https://ocgo.example/inference/go/systemone/v1/systemone",
        model="jev-1.16",
        key="provider-secret",
        extra_headers={"X-Session": "session-value"},
    )
    seen = []
    monkeypatch.setattr(
        "snodo.decision_endpoint.resolve_decision_endpoint",
        lambda value: (seen.append(value) or endpoint),
    )
    monkeypatch.setattr(
        "snodo.config.ConfigManager.get_providers",
        lambda self: (_ for _ in ()).throw(AssertionError("typesafe lookup must not run")),
    )
    monkeypatch.setenv("TYPESAFE_API_KEY", "environment-secret")
    captured = {}

    def post(url, **kwargs):
        captured.update(url=url, **kwargs)
        return Response({"answers": {"model": {
            "choice": "b", "probabilities": {"a": 0.2, "b": 0.8}, "confidence": 0.7,
        }}})

    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", post)
    choice = choose_model(
        ["a", "b"], "quality", "task details", provider_model="ocgo/jev-1.16",
    )

    assert seen == ["ocgo/jev-1.16"]
    assert choice.model == "b" and choice.decided_by == "jev"
    assert captured["url"] == endpoint.address
    assert captured["headers"] == {
        "Authorization": "Bearer provider-secret",
        "X-Session": "session-value",
    }
    assert captured["json"]["model"] == "jev-1.16"
    assert captured["json"]["state"] == "task details"
    assert captured["timeout"] == 15


def test_without_named_provider_request_is_unchanged(monkeypatch):
    from snodo.config import ConfigManager

    monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {})
    monkeypatch.setenv("TYPESAFE_API_KEY", "environment-secret")
    captured = {}

    def post(url, **kwargs):
        captured.update(url=url, **kwargs)
        return Response({"answers": {"model": {"choice": "b", "probabilities": {"b": 1}}}})

    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", post)
    assert choose_model(["a", "b"], "quality", "task details").model == "b"
    assert captured["url"] == "https://api.typesafe.ai/v1/systemone"
    assert captured["headers"] == {"Authorization": "Bearer environment-secret"}
    assert captured["json"]["model"] == "jev-latest"
    assert captured["json"]["state"] == "task details"
    assert set(captured["json"]) == {"model", "state", "questions"}
    assert captured["timeout"] == 15


def _write_selector_config(tmp_path, monkeypatch, providers):
    import yaml

    monkeypatch.setenv("SNODO_HOME", str(tmp_path))
    (tmp_path / "config.yml").write_text(
        yaml.safe_dump({"providers": providers}), encoding="utf-8",
    )


def test_unknown_named_provider_falls_back_with_provider_name(tmp_path, monkeypatch):
    _write_selector_config(tmp_path, monkeypatch, {})
    monkeypatch.setenv("TYPESAFE_API_KEY", "environment-secret")
    monkeypatch.setattr(
        "snodo_validator_tool_jev.httpx.post",
        lambda *args, **kwargs: pytest.fail("HTTP must not be called"),
    )
    warnings = []
    choice = choose_model(
        ["first", "second"], "quality", "task",
        warn=warnings.append, provider_model="missing/jev-1.16",
    )
    assert choice.model == "first" and choice.decided_by == "default"
    assert "missing" in choice.reason and "missing" in warnings[0]
    assert "environment-secret" not in choice.reason
    assert "environment-secret" not in warnings[0]


def test_named_provider_without_key_falls_back_without_typesafe(tmp_path, monkeypatch):
    _write_selector_config(tmp_path, monkeypatch, {
        "ocgo": {
            "base_url": "https://gateway.example/v1",
            "api_key": "",
            "api_key_env": "",
            "extra_headers": {"X-Secret": "header-secret"},
        },
    })
    monkeypatch.setenv("TYPESAFE_API_KEY", "environment-secret")
    monkeypatch.setattr(
        "snodo_validator_tool_jev.httpx.post",
        lambda *args, **kwargs: pytest.fail("HTTP must not be called"),
    )
    warnings = []
    choice = choose_model(
        ["first", "second"], "quality", "task",
        warn=warnings.append, provider_model="ocgo/jev-1.16",
    )
    assert choice.model == "first" and choice.decided_by == "default"
    assert "ocgo" in choice.reason and "ocgo" in warnings[0]
    for text in (choice.reason, warnings[0]):
        assert "environment-secret" not in text
        assert "header-secret" not in text


@pytest.mark.parametrize("failure", ["timeout", "http"])
def test_named_provider_request_failure_does_not_leak_key(monkeypatch, failure):
    from types import SimpleNamespace

    endpoint = SimpleNamespace(
        address="https://ocgo.example/v1/systemone",
        model="jev-1.16",
        key="provider-secret",
        extra_headers={"X-Secret": "header-secret"},
    )
    monkeypatch.setattr(
        "snodo.decision_endpoint.resolve_decision_endpoint", lambda value: endpoint,
    )

    def post(*args, **kwargs):
        if failure == "timeout":
            raise httpx.TimeoutException("provider-secret header-secret")
        request = httpx.Request("POST", "https://example.test")
        raise httpx.HTTPStatusError(
            "provider-secret header-secret", request=request,
            response=httpx.Response(503, request=request),
        )

    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", post)
    warnings = []
    choice = choose_model(
        ["first", "second"], "quality", "task",
        warn=warnings.append, provider_model="ocgo/jev-1.16",
    )
    assert choice.model == "first" and choice.decided_by == "default"
    assert "provider-secret" not in choice.reason
    assert "provider-secret" not in warnings[0]
    assert "header-secret" not in choice.reason
    assert "header-secret" not in warnings[0]

@pytest.mark.parametrize("status", [401, 402, 403, 404, 429, 500])
@pytest.mark.parametrize("named_model", [False, True])
def test_http_error_names_status_provider_model_and_hint(monkeypatch, status, named_model):
    from types import SimpleNamespace

    if named_model:
        from snodo.config import ConfigManager

        key = "provider-secret"
        provider = "ocgo"
        model = "jev-1.16"
        address = "https://ocgo.example/v1/systemone"
        endpoint = SimpleNamespace(
            address=address,
            model=model,
            key=key,
            extra_headers={"X-Secret": "header-secret"},
        )
        monkeypatch.setattr(
            "snodo.decision_endpoint.resolve_decision_endpoint", lambda value: endpoint,
        )
        options = {"provider_model": "ocgo/jev-1.16"}
    else:
        from snodo.config import ConfigManager

        key = "private-key"
        provider = "typesafe"
        model = "jev-latest"
        address = "https://example.test/v1/systemone"
        monkeypatch.setattr(ConfigManager, "get_providers", lambda self: {})
        monkeypatch.setenv("TYPESAFE_API_KEY", key)
        options = {}

    def post(*args, **kwargs):
        request = httpx.Request("POST", address)
        response = httpx.Response(
            status, request=request, text=f"answer-body-secret {key}",
        )
        raise httpx.HTTPStatusError(
            f"{key} answer-body-secret header-secret {address}",
            request=request, response=response,
        )

    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", post)
    warnings = []
    choice = choose_model(
        ["first", "second"], "quality", "task",
        warn=warnings.append, **options,
    )

    assert choice.model == "first"
    assert choice.decided_by == "default"
    assert choice.probability is None
    assert len(warnings) == 1
    reason = choice.reason
    assert f"HTTP {status}" in reason
    assert provider in reason
    assert model in reason
    for text in (reason, warnings[0]):
        assert key not in text
        assert "answer-body-secret" not in text
        assert "header-secret" not in text
        assert address not in text
    if status == 401:
        assert "key" in reason
        assert "snodo models" not in reason
    elif status == 403:
        assert "key" in reason
        assert "allowed" in reason
        assert "enabled" in reason
        assert f"snodo models --provider {provider}" in reason
    elif status == 404:
        assert "model id" in reason
        assert "decision address" in reason
        assert f"snodo models --provider {provider}" in reason
    elif status in (402, 429):
        assert "limit" in reason
        assert "balance" in reason
        assert "snodo models" not in reason
    else:
        assert reason == (
            f"error: HTTP {status} from the decision API for provider "
            f"{provider}, model {model}"
        )

