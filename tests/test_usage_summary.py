from snodo.usage_summary import render_usage_summary, summarize_usage

def test_litellm_and_in_place_records_aggregate_with_fallbacks():
    summary = summarize_usage([
        {"role": "coder", "input_tokens": None, "output_tokens": None,
         "prompt_tokens": 100, "completion_tokens": 25, "duration_ms": 5000},
        {"role": "coder", "input_tokens": 50, "output_tokens": 10,
         "prompt_tokens": None, "completion_tokens": None, "duration_ms": 1000},
    ])
    coder = summary["rows"][0]
    assert (coder["input_tokens"], coder["output_tokens"]) == (150, 35)
    assert coder["calls"] == 2
    assert coder["output_tokens_per_second"] == 35 / 6
    assert coder["rate_source"] == "calculated"

def test_unknown_tokens_and_missing_or_zero_duration_are_not_zero_rates():
    summary = summarize_usage([
        {"role": "validator", "input_tokens": None, "output_tokens": None, "duration_ms": 0},
        {"role": "validator", "duration_ms": None},
    ])
    row = summary["rows"][0]
    assert row["input_tokens"] is None
    assert row["output_tokens"] is None
    assert row["output_tokens_per_second"] is None
    assert row["time_seconds"] is None
    assert row["wall_time_seconds"] is None
    lines = render_usage_summary(summary)
    assert lines[1] == "validator: n/a | n/a | — | n/a"

def test_reported_rate_precedes_calculation():
    row = summarize_usage([{
        "role": "coder", "output_tokens": 60, "duration_ms": 1000,
        "output_tokens_per_second": 42.5,
    }])["rows"][0]
    assert row["output_tokens_per_second"] == 42.5
    assert row["rate_source"] == "reported"

def test_roles_and_recon_agents_get_separate_rows_and_render():
    summary = summarize_usage([
        {"role": "coder", "input_tokens": 10, "output_tokens": 5, "duration_ms": 1000},
        {"role": "validator:adr", "input_tokens": 20, "output_tokens": 4, "duration_ms": 2000},
        {"agent": "recon:api", "input_tokens": 8, "output_tokens": 2, "duration_ms": 500},
    ], total_elapsed_seconds=9)
    assert [row["role"] for row in summary["rows"]] == ["coder", "validator:adr", "recon:api"]
    assert summary["total_elapsed_seconds"] == 9
    lines = render_usage_summary(summary)
    assert lines[0].startswith("Usage:")
    assert "recon:api: 8 | 2 | 0.5s | 4.0 C" in lines
    assert summary["total"]["time_seconds"] == 3.5
    assert lines[-1].startswith("total: 38 | 11 | 3.5s |")
    assert render_usage_summary(summary, 9)[-1].startswith("total: 38 | 11 | 9.0s |")
    assert len(lines) == 5

def test_model_rows_group_calls_tokens_time_and_rate_per_role_and_model():
    summary = summarize_usage([
        {"role": "validator", "model": "m1", "input_tokens": 10, "output_tokens": 20, "duration_ms": 1000},
        {"role": "validator", "model": "m2", "input_tokens": 30, "output_tokens": 15, "duration_ms": 3000},
        {"role": "validator", "model": "m1", "input_tokens": 5, "output_tokens": 10, "duration_ms": 1000},
    ])
    first, second = summary["model_rows"]
    assert (first["role"], first["model"], first["calls"]) == ("validator", "m1", 2)
    assert (first["input_tokens"], first["output_tokens"], first["time_seconds"]) == (15, 30, 2)
    assert first["output_tokens_per_second"] == 15
    assert first["rate_source"] == "calculated"
    assert (second["model"], second["calls"], second["input_tokens"], second["output_tokens"]) == ("m2", 1, 30, 15)
    assert second["time_seconds"] == 3
    assert second["output_tokens_per_second"] == 5
    assert [row["role"] for row in summary["rows"]] == ["validator"]
    assert summary["rows"][0]["calls"] == 3

def test_model_rows_without_usable_model_match_role_rows_and_preserve_totals():
    records = [
        {"role": "coder", "input_tokens": 10, "output_tokens": 5, "duration_ms": 1000},
        {"role": "coder", "model": "", "input_tokens": None, "output_tokens": None},
        {"role": "coder", "model": 42, "input_tokens": 2, "output_tokens": 3, "duration_ms": 1000},
    ]
    summary = summarize_usage(records, total_elapsed_seconds=8)
    assert len(summary["model_rows"]) == 1
    model_row = summary["model_rows"][0]
    assert model_row["model"] is None
    assert {key: value for key, value in model_row.items() if key != "model"} == summary["rows"][0]
    assert summary["rows"] == summarize_usage(records)["rows"]
    assert summary["total"] == summarize_usage(records)["total"]
    assert summary["total_elapsed_seconds"] == 8


def test_render_model_rows_with_labels_and_unchanged_total():
    summary = summarize_usage([
        {"role": "coder", "model": "m5/qwen4", "input_tokens": 20, "output_tokens": 4, "duration_ms": 2000},
        {"role": "coder", "model": "m2/other", "input_tokens": 10, "output_tokens": 6, "duration_ms": 1000},
    ])
    assert render_usage_summary(summary) == [
        "Usage: role | input tokens | output tokens | model time / wall time | output tok/s",
        "coder (m5/qwen4): 20 | 4 | 2.0s | 2.0 C",
        "coder (m2/other): 10 | 6 | 1.0s | 6.0 C",
        "total: 30 | 10 | 3.0s | 3.3 C",
    ]


def test_render_missing_or_matching_models_preserves_old_lines():
    expected = [
        "Usage: role | input tokens | output tokens | model time / wall time | output tok/s",
        "coder: 20 | 4 | 2.0s | 2.0 C",
        "total: 20 | 4 | 2.0s | 2.0 C",
    ]
    without_model = summarize_usage([{"role": "coder", "input_tokens": 20, "output_tokens": 4, "duration_ms": 2000}])
    same_model = summarize_usage([{"role": "coder", "model": "coder", "input_tokens": 20, "output_tokens": 4, "duration_ms": 2000}])
    assert render_usage_summary(without_model) == expected
    assert render_usage_summary(same_model) == expected
    assert render_usage_summary({"rows": without_model["rows"], "total": without_model["total"]}) == expected


def test_in_place_coder_wall_time_is_labelled_and_no_calculated_rate():
    summary = summarize_usage([{
        "role": "coder", "source": "inplace_coder",
        "input_tokens": 10, "output_tokens": 5, "duration_ms": 2000,
    }])
    row = summary["rows"][0]
    assert row["time_seconds"] is None
    assert row["wall_time_seconds"] == 2.0
    assert row["output_tokens_per_second"] is None
    assert row["rate_source"] is None
    line = render_usage_summary(summary)[1]
    assert " | 2.0s wall | n/a" in line


def test_in_place_coder_keeps_provider_reported_rate():
    summary = summarize_usage([{
        "role": "coder", "source": "inplace_coder",
        "input_tokens": 10, "output_tokens": 5, "duration_ms": 2000,
        "output_tokens_per_second": 12.5,
    }])
    row = summary["rows"][0]
    assert row["time_seconds"] is None
    assert row["wall_time_seconds"] == 2.0
    assert row["output_tokens_per_second"] == 12.5
    assert row["rate_source"] == "reported"
    line = render_usage_summary(summary)[1]
    assert " | 2.0s wall | 12.5 R" in line


def test_mixed_role_keeps_model_time_and_wall_time_separate():
    summary = summarize_usage([
        {"role": "coder", "input_tokens": 10, "output_tokens": 5, "duration_ms": 1000},
        {"role": "coder", "source": "inplace_coder",
         "input_tokens": 20, "output_tokens": 10, "duration_ms": 3000},
    ])
    row = summary["rows"][0]
    assert row["time_seconds"] == 1.0
    assert row["wall_time_seconds"] == 3.0
    assert row["output_tokens_per_second"] == 5.0
    assert row["rate_source"] == "calculated"
    line = render_usage_summary(summary)[1]
    assert " | 1.0s model + 3.0s wall | 5.0 C" in line
    total = summary["total"]
    assert total["time_seconds"] == 1.0
    assert total["wall_time_seconds"] == 3.0
    assert total["output_tokens_per_second"] == 5.0
