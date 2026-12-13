from io import StringIO

from rich.console import Console

from snodo.dashboard.widgets.usage_table import usage_table


def _render(summary):
    output = StringIO()
    Console(file=output, width=100, force_terminal=False).print(usage_table(summary))
    return output.getvalue()


def test_usage_table_renders_columns_totals_and_caption():
    rendered = _render({
        "rows": [
            {"role": "worker", "calls": 3, "input_tokens": 1_318_036,
             "output_tokens": 27_262, "time_seconds": 298.2,
             "output_tokens_per_second": 91.4, "rate_source": "calculated"},
            {"role": "validator", "calls": 1, "input_tokens": 42,
             "output_tokens": 30, "time_seconds": 2.0,
             "output_tokens_per_second": 15.0, "rate_source": "reported"},
        ],
        "total": {"role": "total", "calls": 4, "input_tokens": 1_318_078,
                  "output_tokens": 27_292, "time_seconds": 300.2,
                  "output_tokens_per_second": 90.9, "rate_source": "calculated"},
    })
    for text in ("Role", "Calls", "Input tokens", "Output tokens", "Model time",
                 "Output tok/s", "1,318,036", "total", "R reported by the provider",
                 "C calculated from model time"):
        assert text in rendered


def test_usage_table_unknown_values_and_empty_summary_render():
    rendered = _render({
        "rows": [{"role": "unknown", "calls": 1, "input_tokens": None,
                  "output_tokens": None, "time_seconds": None,
                  "output_tokens_per_second": None, "rate_source": None}],
        "total": {"role": "total", "calls": 1, "input_tokens": None,
                  "output_tokens": None, "time_seconds": None,
                  "output_tokens_per_second": None, "rate_source": None},
    })
    assert "—" in rendered
    assert "None" not in rendered
    assert _render({"rows": [], "total": {"role": "total", "calls": 0}})


def test_usage_table_renders_model_rows_when_models_are_known():
    row = {"role": "coder", "calls": 1, "input_tokens": 10,
           "output_tokens": 5, "time_seconds": 1.0,
           "output_tokens_per_second": 5.0, "rate_source": "calculated"}
    rendered = _render({
        "rows": [row],
        "model_rows": [{**row, "model": "vendor/model-a"},
                       {**row, "model": "vendor/model-b"}],
        "total": {**row, "role": "total", "calls": 2},
    })
    assert "Model" in rendered
    assert "vendor/model-a" in rendered
    assert "vendor/model-b" in rendered
    assert rendered.count("coder") == 2
    assert "total" in rendered
