"""Tests for price estimation from the cached models.dev catalog.

FILE: tests/infrastructure/test_model_price_estimate.py
"""

from snodo.infrastructure import model_price_estimate
from snodo.infrastructure.model_price_estimate import estimate_cost, find_price


def _catalog(**providers):
    return {"providers": providers}


def _models(**models):
    return {"models": models}


def _entry(inp, outp, cache_read=None):
    cost = {"input": inp, "output": outp}
    if cache_read is not None:
        cost["cache_read"] = cache_read
    return {"cost": cost}


def test_exact_match():
    catalog = _catalog(openrouter=_models(qwen4=_entry(0.2, 0.8, 0.05)))
    price = find_price("qwen4", catalog)
    assert price is not None
    assert price.input == 0.2
    assert price.output == 0.8
    assert price.cache_read == 0.05
    assert price.matched_id == "qwen4"
    assert price.exact is True


def test_tag_suffix_is_removed():
    catalog = _catalog(openrouter=_models(qwen4=_entry(0.2, 0.8)))
    price = find_price("qwen4:free", catalog)
    assert price is not None
    assert price.matched_id == "qwen4"
    assert price.exact is True
    assert price.cache_read is None


def test_coder_prefixed_and_routed_names():
    catalog = _catalog(
        openrouter=_models(
            **{
                "anthropic/claude-sonnet-4": _entry(3.0, 15.0),
                "claude-sonnet-4": _entry(3.0, 15.0),
            }
        )
    )
    for name in (
        "claude-sonnet-4",
        "anthropic/claude-sonnet-4",
        "opencode-cli/anthropic/claude-sonnet-4",
        "opencode-cli/claude-sonnet-4",
        "opencode/claude-sonnet-4",
    ):
        price = find_price(name, catalog)
        assert price is not None, name
        assert price.input == 3.0
        assert price.output == 15.0
        assert price.exact is True


def test_unique_best_fit_is_not_exact():
    catalog = _catalog(
        openrouter=_models(
            **{
                "qwen4-35b-a3b": _entry(0.1, 0.4),
                "qwen4-72b-a3b-long": _entry(0.5, 2.0),
            }
        )
    )
    price = find_price("qwen4", catalog)
    assert price is not None
    assert price.matched_id == "qwen4-35b-a3b"
    assert price.exact is False


def test_tie_with_different_prices_returns_none():
    catalog = _catalog(
        openrouter=_models(
            **{
                "foo-a": _entry(1.0, 2.0),
                "foo-b": _entry(1.0, 3.0),
            }
        )
    )
    assert find_price("foo", catalog) is None


def test_tie_with_identical_prices_is_accepted():
    catalog = _catalog(
        openrouter=_models(
            **{
                "foo-a": _entry(1.0, 2.0, 0.1),
                "foo-b": _entry(1.0, 2.0, 0.1),
            }
        )
    )
    price = find_price("foo", catalog)
    assert price is not None
    assert price.input == 1.0
    assert price.output == 2.0
    assert price.cache_read == 0.1
    assert price.exact is False


def test_provider_name_is_not_part_of_the_candidate_tokens():
    catalog = _catalog(
        openrouter=_models(
            **{
                "foo/bar": _entry(1.0, 2.0),
                "foo/bar-mini": _entry(0.1, 0.2),
            }
        )
    )
    price = find_price("bar", catalog)
    assert price is not None
    assert price.matched_id == "foo/bar"
    assert price.exact is True


def test_unknown_name_returns_none():
    catalog = _catalog(openrouter=_models(qwen4=_entry(0.2, 0.8)))
    assert find_price("does-not-exist", catalog) is None


def test_name_without_alphanumeric_tokens_returns_none():
    catalog = _catalog(openrouter=_models(qwen4=_entry(0.2, 0.8)))
    assert find_price("---", catalog) is None


def test_no_catalog_returns_none(monkeypatch):
    monkeypatch.setattr(model_price_estimate, "get_cached_catalog", lambda: None)
    assert find_price("qwen4") is None
    assert find_price("qwen4", {}) is None


def test_default_catalog_comes_from_cached_catalog(monkeypatch):
    catalog = _catalog(openrouter=_models(qwen4=_entry(0.2, 0.8)))
    called = []
    monkeypatch.setattr(
        model_price_estimate,
        "get_cached_catalog",
        lambda: called.append(1) or catalog,
    )
    price = find_price("qwen4")
    assert price is not None
    assert called


def test_falls_back_when_openrouter_has_no_match():
    catalog = _catalog(
        openrouter=_models(**{"other-model": _entry(9.0, 9.0)}),
        other=_models(qwen4=_entry(0.2, 0.8)),
    )
    price = find_price("qwen4", catalog)
    assert price is not None
    assert price.matched_id == "qwen4"
    assert price.input == 0.2


def test_openrouter_is_searched_before_other_providers():
    catalog = _catalog(
        openrouter=_models(qwen4=_entry(0.2, 0.8)),
        other=_models(qwen4=_entry(5.0, 5.0)),
    )
    price = find_price("qwen4", catalog)
    assert price is not None
    assert price.input == 0.2


def test_entries_without_numeric_input_and_output_are_skipped():
    catalog = _catalog(
        openrouter=_models(
            **{
                "qwen4": {"cost": None},
                "qwen4-free": {"cost": {"input": None, "output": 0.0}},
                "qwen4-paid": _entry(0.2, 0.8),
            }
        )
    )
    price = find_price("qwen4", catalog)
    assert price is not None
    assert price.matched_id == "qwen4-paid"
    assert price.exact is False


def test_estimate_cost_with_cache_read_rate():
    catalog = _catalog(openrouter=_models(qwen4=_entry(2.0, 10.0, 0.5)))
    # 1M uncached input ($2) + 2M cache reads ($1) + 0.5M output ($5)
    cost = estimate_cost("qwen4", 1_000_000, 2_000_000, 500_000, catalog)
    assert cost == 8.0


def test_estimate_cost_without_cache_read_rate_uses_input_rate():
    catalog = _catalog(openrouter=_models(qwen4=_entry(2.0, 10.0)))
    # 1M uncached input ($2) + 2M cache reads at input rate ($4) + 0.5M output ($5)
    cost = estimate_cost("qwen4", 1_000_000, 2_000_000, 500_000, catalog)
    assert cost == 11.0


def test_estimate_cost_unknown_name_returns_none():
    catalog = _catalog(openrouter=_models(qwen4=_entry(2.0, 10.0)))
    assert estimate_cost("unknown", 1000, 0, 500, catalog) is None
