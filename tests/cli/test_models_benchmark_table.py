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
