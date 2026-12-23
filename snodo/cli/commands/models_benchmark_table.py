"""Render context benchmark rows as a compact comparison table.

The table makes it easy to compare time to first token and throughput
across context sizes and cold versus cache-warm states.
"""

_HEADERS = ("Context", "Cache", "TTFT", "Decode", "Overall")


def _context_label(tokens: int | None) -> str:
    if tokens is None:
        return "-"
    if tokens % 1000 == 0:
        return f"{tokens // 1000}K"
    return f"{tokens / 1000:.1f}K"


def _ttft(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.2f}s"


def _rate(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.1f} t/s"


def _cells(row: dict) -> tuple[str, str, str, str, str]:
    cache = row.get("cache")
    return (
        _context_label(row.get("context_tokens")),
        "-" if cache is None else str(cache),
        _ttft(row.get("time_to_first_token")),
        _rate(row.get("decode_tok_per_sec")),
        _rate(row.get("overall_tok_per_sec")),
    )


def render_benchmark_table(rows: list[dict]) -> str:
    """Return benchmark rows as an ASCII table grouped by context size."""
    cells = [_cells(row) for row in rows]
    widths = [
        max([len(header)] + [len(row[i]) for row in cells])
        for i, header in enumerate(_HEADERS)
    ]

    def format_line(values) -> str:
        return " | ".join(
            value.ljust(widths[i]) for i, value in enumerate(values)
        ).rstrip()

    header = format_line(_HEADERS)
    lines = [header, "-" * len(header)]
    previous_tokens: object = None
    first = True
    for row, values in zip(rows, cells):
        tokens = row.get("context_tokens")
        if not first and tokens != previous_tokens:
            lines.append("")
        lines.append(format_line(values))
        previous_tokens = tokens
        first = False
    return "\n".join(lines)


def print_benchmark_table(rows: list[dict]) -> None:
    """Print the benchmark comparison table for *rows*."""
    print(render_benchmark_table(rows))


render_context_table = render_benchmark_table
print_context_table = print_benchmark_table
