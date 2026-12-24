from snodo.cli.commands.models_benchmark_table import (
    BenchmarkTable,
    print_benchmark_table,
    render_benchmark_table,
)


def _row(context_tokens, cache="Cold", ttft=1.0, decode=100.0, overall=50.0):
    return {
        "context_tokens": context_tokens,
        "cache": cache,
        "time_to_first_token": ttft,
        "decode_tok_per_sec": decode,
        "overall_tok_per_sec": overall,
    }


def _data_cells(text):
    lines = [line for line in text.splitlines() if "|" in line]
    return [line.split(" | ") for line in lines[1:]]


def test_context_labels_scale_to_thousands_and_keep_one_decimal():
    rows = [
        _row(1000),
        _row(32000),
        _row(112000),
        _row(946000),
        _row(32500),
        _row(None),
    ]
    labels = [cells[0].strip() for cells in _data_cells(render_benchmark_table(rows))]
    assert labels == ["1K", "32K", "112K", "946K", "32.5K", "-"]


def test_single_group_renders_exact_text():
    rows = [
        _row(112000, "Cold", 14.60, 263.7, 102.8),
        _row(112000, "Warm", 0.12, 249.7, 266.0),
    ]
    assert render_benchmark_table(rows) == (
        "Context | Cache | TTFT     | Decode     | Overall\n"
        "-------------------------------------------------\n"
        "112K    | Cold  | 14.60s   | 263.7 t/s  | 102.8 t/s\n"
        "112K    | Warm  | 0.12s    | 249.7 t/s  | 266.0 t/s"
    )


def test_groups_are_separated_by_one_blank_line():
    rows = [
        _row(112000, "Cold", 14.60, 263.7, 102.8),
        _row(112000, "Warm", 0.12, 249.7, 266.0),
        _row(268000, "Cold", 35.19, 235.6, 90.1),
        _row(268000, "Warm", 0.20, 231.6, 220.4),
    ]
    text = render_benchmark_table(rows)
    assert "\n\n" in text
    assert text.count("\n\n") == 1
    lines = text.splitlines()
    blank = lines.index("")
    assert lines[blank - 1].startswith("112K")
    assert lines[blank + 1].startswith("268K")


def test_missing_values_render_as_not_available():
    rows = [_row(None, "-", None, None, None)]
    text = render_benchmark_table(rows)
    assert "n/a" in text
    cells = _data_cells(text)[0]
    assert cells[0].strip() == "-"
    assert cells[2].strip() == "n/a"
    assert cells[3].strip() == "n/a"
    assert cells[4].strip() == "n/a"
    assert "None" not in text


def test_columns_align_when_cells_have_different_widths():
    rows = [
        _row(1000, "Cold", 1.20, 9.1, 5.0),
        _row(32000, "Warm", 100.50, 1234.5, 123.4),
    ]
    lines = [
        line for line in render_benchmark_table(rows).splitlines() if "|" in line
    ]
    pipe_positions = [
        [i for i, ch in enumerate(line) if ch == "|"] for line in lines
    ]
    assert pipe_positions[0] == pipe_positions[1] == pipe_positions[2]
    assert lines[1].index("1.20s") == lines[2].index("100.50s")
    assert lines[1].index("9.1 t/s") == lines[2].index("1234.5 t/s")


def test_empty_rows_render_only_header_and_rule():
    header = "Context | Cache | TTFT     | Decode     | Overall"
    assert render_benchmark_table([]) == f"{header}\n{'-' * len(header)}"


def test_print_benchmark_table_prints_rendered_table(capsys):
    rows = [_row(112000, "Cold", 14.60, 263.7, 102.8)]
    print_benchmark_table(rows)
    assert capsys.readouterr().out == render_benchmark_table(rows) + "\n"


def test_incremental_formatting_matches_batch_and_groups():
    rows = [_row(None), _row(None, "Warm"), _row(1000), _row(None)]
    table = BenchmarkTable()
    header = table.header()
    pieces = [table.row(row) for row in rows]
    assert not pieces[0].startswith("\n")
    assert not pieces[1].startswith("\n")
    assert pieces[2].startswith("\n")
    assert pieces[3].startswith("\n")
    assert "\n".join([header, *pieces]) == render_benchmark_table(rows)
    assert all(line == line.rstrip() for line in render_benchmark_table(rows).splitlines())


def test_long_values_overflow_without_truncation():
    row = _row(123456789000, "ExtraLongCache", 10000.0, 10000.0, 10000.0)
    text = BenchmarkTable().row(row)
    for value in ("123456789K", "ExtraLongCache", "10000.00s", "10000.0 t/s"):
        assert value in text
    assert text.count("10000.0 t/s") == 2


def test_printing_each_piece_flushes_and_matches_batch(monkeypatch):
    import io
    import sys

    class RecordingOutput(io.StringIO):
        def __init__(self):
            super().__init__()
            self.flushes = 0

        def flush(self):
            self.flushes += 1
            super().flush()

    output = RecordingOutput()
    monkeypatch.setattr(sys, "stdout", output)
    rows = [_row(1000), _row(1000, "Warm"), _row(2000)]
    table = BenchmarkTable()
    table.print_header()
    assert output.flushes == 1
    for count, row in enumerate(rows, start=2):
        table.print_row(row)
        assert output.flushes == count
    assert output.getvalue() == render_benchmark_table(rows) + "\n"
    print_benchmark_table(rows)
    assert output.flushes == len(rows) + 2


def test_model_column_header_and_rule_span_whole_header():
    table = BenchmarkTable(models=["m5/qwen4", "m5/mistral5-nano"])
    header = "Model            | Context | Cache | TTFT     | Decode     | Overall"
    assert table.header() == f"{header}\n{'-' * len(header)}"


def test_model_column_streams_rows_and_groups_by_model(capsys):
    models = ["m5/qwen4", "m5/mistral5-nano"]
    rows = [
        {**_row(1000), "model": models[0]},
        {**_row(32000), "model": models[0]},
        {**_row(1000), "model": models[1]},
        {**_row(32000), "model": models[1]},
    ]
    table = BenchmarkTable(models=models)
    table.print_header()
    for row in rows:
        table.print_row(row)
    text = capsys.readouterr().out
    assert text == render_benchmark_table(rows, models=models) + "\n"
    lines = text.splitlines()
    assert lines[0].startswith("Model")
    assert lines[1] == "-" * len(lines[0])
    assert lines[2].startswith("m5/qwen4")
    assert lines[3].startswith("m5/qwen4")
    assert lines[4] == ""
    assert lines[5].startswith("m5/mistral5-nano")
    assert lines[6].startswith("m5/mistral5-nano")
    assert text.count("\n\n") == 1


def test_model_column_width_expands_for_long_names():
    long_name = "provider/very-long-model-name"
    row = {**_row(1000), "model": long_name}
    text = BenchmarkTable(models=[long_name]).row(row)
    assert row["model"] in text
    header = BenchmarkTable(models=[long_name]).header()
    header_line = header.splitlines()[0]
    assert header_line.startswith("Model" + " " * (len(long_name) - len("Model")))
    assert header.splitlines()[1] == "-" * len(header_line)


def test_without_model_names_output_is_unchanged():
    rows = [{**_row(1000), "model": "ignored"}, _row(2000)]
    expected = (
        "Context | Cache | TTFT     | Decode     | Overall\n"
        "-------------------------------------------------\n"
        "1K      | Cold  | 1.00s    | 100.0 t/s  | 50.0 t/s\n"
        "\n"
        "2K      | Cold  | 1.00s    | 100.0 t/s  | 50.0 t/s"
    )
    assert render_benchmark_table(rows) == expected
    assert render_benchmark_table(rows, models=None) == expected
    assert render_benchmark_table(rows, models=[]) == expected
    assert print_benchmark_table(rows) is None


def test_sessions_columns_are_added_after_overall():
    rows = [
        {
            **_row(112000, "Cold", 14.60, 263.7, 102.8),
            "sessions": 3,
            "sessions_ok": 3,
            "total_tok_per_sec": 308.4,
        },
        {
            **_row(112000, "Warm", 0.12, 249.7, 266.0),
            "sessions": 3,
            "sessions_ok": 3,
            "total_tok_per_sec": 798.0,
        },
    ]
    table = BenchmarkTable(sessions=3)
    header = (
        "Context | Cache | TTFT     | Decode     | Overall    | Sess   | Total"
    )
    assert table.header() == f"{header}\n{'-' * len(header)}"
    text = render_benchmark_table(rows, sessions=3)
    lines = text.splitlines()
    assert lines[0] == header
    assert lines[1] == "-" * len(header)
    cells = _data_cells(text)
    assert len(cells) == 2
    assert all(len(row) == 7 for row in cells)
    assert cells[0][5].strip() == "3"
    assert cells[0][6].strip() == "308.4 t/s"
    assert cells[1][5].strip() == "3"
    assert cells[1][6].strip() == "798.0 t/s"


def test_sessions_cell_reports_partial_success():
    row = {
        **_row(1000, "Cold", 1.0, 100.0, 50.0),
        "sessions": 3,
        "sessions_ok": 2,
        "total_tok_per_sec": 80.0,
    }
    cells = _data_cells(render_benchmark_table([row], sessions=3))[0]
    assert cells[5].strip() == "2 of 3"
    assert cells[6].strip() == "80.0 t/s"


def test_sessions_missing_values_render_as_placeholders():
    row = _row(1000, "Cold", 1.0, 100.0, 50.0)
    text = render_benchmark_table([row], sessions=3)
    cells = _data_cells(text)[0]
    assert len(cells) == 7
    assert cells[5].strip() == "n/a"
    assert cells[6].strip() == "n/a"
    assert "None" not in text


def test_sessions_one_ignores_session_fields_and_keeps_output_unchanged():
    row = _row(1000, "Cold", 1.0, 100.0, 50.0)
    with_sessions = {
        **row,
        "sessions": 3,
        "sessions_ok": 2,
        "total_tok_per_sec": 80.0,
    }
    assert render_benchmark_table([with_sessions], sessions=1) == (
        render_benchmark_table([row])
    )
    assert render_benchmark_table([with_sessions]) == render_benchmark_table([row])


def test_concurrent_print_row_calls_produce_whole_lines(monkeypatch):
    import io
    import sys
    import threading

    output = io.StringIO()
    monkeypatch.setattr(sys, "stdout", output)
    table = BenchmarkTable(sessions=3)
    table.print_header()
    rows = [
        {
            **_row(1000, "Cold", 1.0, 100.0, float(index + 1)),
            "sessions": 3,
            "sessions_ok": 3,
            "total_tok_per_sec": float(100 + index),
        }
        for index in range(40)
    ]
    barrier = threading.Barrier(8)
    errors = []

    def worker(subset):
        try:
            barrier.wait()
            for row in subset:
                table.print_row(row)
        except Exception as exc:  # pragma: no cover - surfaced by assertion below
            errors.append(exc)

    workers = [
        threading.Thread(target=worker, args=(rows[index::8],))
        for index in range(8)
    ]
    for thread in workers:
        thread.start()
    for thread in workers:
        thread.join()

    assert not errors
    lines = output.getvalue().splitlines()
    assert lines[0].startswith("Context")
    assert lines[1] == "-" * len(lines[0])
    data_lines = lines[2:]
    assert len(data_lines) == len(rows)
    expected = {
        f"{index + 1:.1f} t/s": f"{100 + index:.1f} t/s"
        for index in range(len(rows))
    }
    seen = set()
    for line in data_lines:
        cells = [cell.strip() for cell in line.split(" | ")]
        assert len(cells) == 7
        assert cells[0] == "1K"
        assert cells[1] == "Cold"
        assert cells[2] == "1.00s"
        assert cells[3] == "100.0 t/s"
        assert cells[5] == "3"
        assert cells[4] in expected
        assert cells[6] == expected[cells[4]]
        seen.add(cells[4])
    assert seen == set(expected)
