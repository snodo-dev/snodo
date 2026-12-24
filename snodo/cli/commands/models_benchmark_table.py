"""Render context benchmark rows as a compact comparison table.

The table makes it easy to compare time to first token and throughput
across context sizes and cold versus cache-warm states.
"""

import threading

_HEADERS = ("Context", "Cache", "TTFT", "Decode", "Overall")
_WIDTHS = (7, 5, 8, 10, 10)
_SESSION_HEADERS = ("Sess", "Total")
_SESSION_WIDTHS = (6, 10)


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


def _session_cells(row: dict) -> tuple[str, str]:
    sessions = row.get("sessions")
    sessions_ok = row.get("sessions_ok")
    if sessions is None or sessions_ok is None:
        session_text = "n/a"
    elif sessions_ok == sessions:
        session_text = str(sessions_ok)
    else:
        session_text = f"{sessions_ok} of {sessions}"
    return session_text, _rate(row.get("total_tok_per_sec"))


def _format_line(values: tuple[str, ...], widths: tuple[int, ...] = _WIDTHS) -> str:
    return " | ".join(value.ljust(width) for value, width in zip(values, widths)).rstrip()


class BenchmarkTable:
    """Format or print a table incrementally, retaining the previous context."""

    def __init__(
        self, models: list[str] | None = None, sessions: int = 1
    ) -> None:
        self._first = True
        self._previous_tokens: object = None
        self._previous_model: object = None
        self._model_width = (
            max(len("Model"), *(len(name) for name in models)) if models else 0
        )
        self._has_model = bool(models)
        self._sessions = sessions
        self._has_sessions = sessions > 1
        self._lock = threading.Lock()

    def _widths(self) -> tuple[int, ...]:
        widths = _WIDTHS
        if self._has_sessions:
            widths = (*widths, *_SESSION_WIDTHS)
        return ((self._model_width, *widths) if self._has_model else widths)

    def header(self) -> str:
        """Return the header and rule, without a trailing newline."""
        headers = _HEADERS
        if self._has_sessions:
            headers = (*headers, *_SESSION_HEADERS)
        if self._has_model:
            headers = ("Model", *headers)
        header = _format_line(headers, self._widths())
        return f"{header}\n{'-' * len(header)}"

    def _row_text(self, row: dict) -> str:
        tokens = row.get("context_tokens")
        model = row.get("model")
        cells = _cells(row)
        if self._has_sessions:
            cells = (*cells, *_session_cells(row))
        if self._has_model:
            separator = (
                "\n" if not self._first and model != self._previous_model else ""
            )
            values = (str(model), *cells)
            self._previous_model = model
        else:
            separator = "\n" if not self._first and tokens != self._previous_tokens else ""
            values = cells
        self._previous_tokens = tokens
        self._first = False
        return separator + _format_line(values, self._widths())

    def row(self, row: dict) -> str:
        """Format a row, including a leading newline between groups."""
        with self._lock:
            return self._row_text(row)

    def print_header(self) -> None:
        """Print and flush the header and rule."""
        with self._lock:
            print(self.header(), flush=True)

    def print_row(self, row: dict) -> None:
        """Print and flush one row."""
        with self._lock:
            print(self._row_text(row), flush=True)


def render_benchmark_table(
    rows: list[dict], models: list[str] | None = None, sessions: int = 1
) -> str:
    """Return benchmark rows as an ASCII table grouped by context size."""
    table = BenchmarkTable(models=models, sessions=sessions)
    return "\n".join([table.header(), *(table.row(row) for row in rows)])


def print_benchmark_table(
    rows: list[dict], models: list[str] | None = None, sessions: int = 1
) -> None:
    """Print the benchmark comparison table for *rows*."""
    print(render_benchmark_table(rows, models=models, sessions=sessions), flush=True)
