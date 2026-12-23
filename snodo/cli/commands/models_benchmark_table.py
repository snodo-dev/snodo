"""Render context benchmark rows as a compact comparison table.

The table makes it easy to compare time to first token and throughput
across context sizes and cold versus cache-warm states.
"""

_HEADERS = ("Context", "Cache", "TTFT", "Decode", "Overall")
_WIDTHS = (7, 5, 8, 10, 10)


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


def _format_line(values: tuple[str, ...], widths: tuple[int, ...] = _WIDTHS) -> str:
    return " | ".join(value.ljust(width) for value, width in zip(values, widths)).rstrip()


class BenchmarkTable:
    """Format or print a table incrementally, retaining the previous context."""

    def __init__(self, models: list[str] | None = None) -> None:
        self._first = True
        self._previous_tokens: object = None
        self._previous_model: object = None
        self._model_width = (
            max(len("Model"), *(len(name) for name in models)) if models else 0
        )
        self._has_model = bool(models)

    def _widths(self) -> tuple[int, ...]:
        return ((self._model_width, *_WIDTHS) if self._has_model else _WIDTHS)

    def header(self) -> str:
        """Return the header and rule, without a trailing newline."""
        headers = ("Model", *_HEADERS) if self._has_model else _HEADERS
        header = _format_line(headers, self._widths())
        return f"{header}\n{'-' * len(header)}"

    def row(self, row: dict) -> str:
        """Format a row, including a leading newline between groups."""
        tokens = row.get("context_tokens")
        model = row.get("model")
        if self._has_model:
            separator = (
                "\n" if not self._first and model != self._previous_model else ""
            )
            values = (str(model), *_cells(row))
            self._previous_model = model
        else:
            separator = "\n" if not self._first and tokens != self._previous_tokens else ""
            values = _cells(row)
        self._previous_tokens = tokens
        self._first = False
        return separator + _format_line(values, self._widths())

    def print_header(self) -> None:
        """Print and flush the header and rule."""
        print(self.header(), flush=True)

    def print_row(self, row: dict) -> None:
        """Print and flush one row."""
        print(self.row(row), flush=True)


def render_benchmark_table(rows: list[dict], models: list[str] | None = None) -> str:
    """Return benchmark rows as an ASCII table grouped by context size."""
    table = BenchmarkTable(models=models)
    return "\n".join([table.header(), *(table.row(row) for row in rows)])


def print_benchmark_table(rows: list[dict], models: list[str] | None = None) -> None:
    """Print the benchmark comparison table for *rows*."""
    print(render_benchmark_table(rows, models=models), flush=True)
