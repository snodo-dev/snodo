import pytest

from snodo.infrastructure.model_scorer import ModelStats, score_models


@pytest.fixture
def stats():
    return [
        ModelStats("a", 20, 18, 300, 1000, 0.02),
        ModelStats("b", 20, 14, 100, 800, 0.01),
        ModelStats("c", 20, 16, 200, 900, 0.015),
    ]


@pytest.mark.parametrize(("objective", "expected"), [
    ("quality", "a"), ("success_rate", "a"), ("cost", "b"), ("speed", "b"),
])
def test_objectives_select_expected(stats, objective, expected):
    assert score_models(stats, ["a", "b", "c"], objective).pick == expected


def test_ties_use_candidate_order():
    data = [ModelStats("a", 10, 5), ModelStats("b", 10, 5)]
    assert score_models(data, ["b", "a"], "quality").pick == "b"


def test_insufficient_or_missing_history_abstains(stats):
    too_thin = [ModelStats("a", 9, 9)]
    for data in (too_thin, stats):
        candidates = ["a", "missing"] if data is stats else ["a"]
        result = score_models(data, candidates, "quality")
        assert result.abstained and result.pick is None and result.reason


def test_required_unknown_metric_abstains(stats):
    data = [stats[0], ModelStats("b", 20, 14, None, 800, 0.01)]
    result = score_models(data, ["a", "b"], "speed")
    assert result.abstained and "Duration" in result.reason


def test_balanced_uses_combined_metrics(stats):
    balanced_stats = [
        ModelStats("quality", 20, 20, 300, 1000, 0.03),
        ModelStats("cost", 20, 10, 300, 1000, 0.01),
        ModelStats("speed", 20, 10, 100, 1000, 0.03),
        ModelStats("middle", 20, 16, 200, 1000, 0.02),
    ]
    result = score_models(balanced_stats, ["quality", "cost", "speed", "middle"], "balanced")
    assert result.pick == "middle"
    assert result.pick not in {"quality", "cost", "speed"}  # best on no individual metric


def test_unknown_objective_raises():
    with pytest.raises(ValueError):
        score_models([], [], "mystery")


def test_quality_is_success_rate_and_result_is_deterministic(stats):
    args = (stats, ["a", "b", "c"], "quality")
    first, second = score_models(*args), score_models(*args)
    assert first == second
    assert first.scores == score_models(stats, ["a", "b", "c"], "success_rate").scores
