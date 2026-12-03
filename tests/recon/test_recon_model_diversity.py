"""Tests for diverse recon model selection."""

from snodo.recon_model_diversity import (
    model_family,
    pick_diverse_models,
    underlying_model,
)


def test_same_underlying_model_from_two_providers_is_picked_once():
    assert pick_diverse_models(["ocgo/deepseek-v4.1-flash", "bailian/deepseek-v4.1-flash"], 2) == [
        "ocgo/deepseek-v4.1-flash"
    ]


def test_new_families_precede_second_models_in_a_family():
    ranked = ["p/gpt-6.2-sol", "p/gpt-6.1-terra", "p/gemini-4-carbon", "p/qwen3.8-flash"]
    assert pick_diverse_models(ranked, 4) == [ranked[0], ranked[2], ranked[3], ranked[1]]


def test_same_family_models_both_returned_when_no_other_family_remains():
    ranked = ["p/gpt-6.2-sol", "q/gpt-6.1-terra"]
    assert pick_diverse_models(ranked, 2) == ranked


def test_n_larger_than_distinct_models_returns_them_all():
    ranked = ["a/qwen3.8-flash", "b/glm-5"]
    assert pick_diverse_models(ranked, 5) == ranked


def test_rank_order_is_preserved_within_family_and_overall_when_uncontended():
    ranked = ["p/gpt-6.2-sol", "p/claude-4", "p/gpt-6.1-terra"]
    assert pick_diverse_models(ranked, 2) == ranked[:2]


def test_extra_path_parts_and_colon_dotted_model_name():
    name = "cf-gateway/responses/openai/gpt:6.2-sol"
    assert underlying_model(name) == "gpt:6.2-sol"
    assert model_family(name) == "gpt"
    assert model_family("google/gemini/gemini-4-carbon") == "gemini"
