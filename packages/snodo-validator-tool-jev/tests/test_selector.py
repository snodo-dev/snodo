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
    assert captured["json"]["questions"]["model"]["criteria"] == {"a": "a", "b": "b"}
    assert "highest-quality" in captured["json"]["questions"]["model"]["instructions"]


@pytest.mark.parametrize("failure", ["missing", "timeout", "http", "malformed", "unknown"])
def test_failures_fall_back_once_without_leaking_key(monkeypatch, failure):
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
    assert "private-key" not in warnings[0]
    assert "first configured model is used" in warnings[0]


def test_single_candidate_and_deduplication(monkeypatch):
    monkeypatch.setenv("TYPESAFE_API_KEY", "secret")
    monkeypatch.setattr("snodo_validator_tool_jev.httpx.post", lambda *a, **k: pytest.fail("HTTP called"))
    choice = choose_model(["only", "only"], "cost", "task")
    assert choice.model == "only" and choice.decided_by == "default"


def test_empty_candidates_raise():
    with pytest.raises(ValueError):
        choose_model([], "quality", "task")
