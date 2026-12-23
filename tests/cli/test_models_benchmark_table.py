from snodo.cli.commands.models_benchmark_table import (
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
        "Context | Cache | TTFT   | Decode    | Overall\n"
        "----------------------------------------------\n"
        "112K    | Cold  | 14.60s | 263.7 t/s | 102.8 t/s\n"
        "112K    | Warm  | 0.12s  | 249.7 t/s | 266.0 t/s"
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
    header = "Context | Cache | TTFT | Decode | Overall"
    assert render_benchmark_table([]) == f"{header}\n{'-' * len(header)}"


def test_print_benchmark_table_prints_rendered_table(capsys):
    rows = [_row(112000, "Cold", 14.60, 263.7, 102.8)]
    print_benchmark_table(rows)
    assert capsys.readouterr().out == render_benchmark_table(rows) + "\n"
