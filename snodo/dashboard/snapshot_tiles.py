"""Plain-data builders for the terminal dashboard's header and metric tiles.

Time-window metrics are accepted as precomputed values from a caller that can
read their authoritative source. The bounded liveness snapshot alone cannot
prove a complete 24-hour history, so missing inputs stay unavailable.
"""

from typing import TypedDict

from snodo.dashboard.liveness import RunRow, is_stale
from snodo.dashboard import snapshot_runs
from snodo.dashboard.stop_words import NEEDS_YOU, NOT_PICKED_UP


class HeaderState(TypedDict):
    label: str
    detail: str


class HourPoint(TypedDict):
    hour: str | None
    landed: int | None


class Tile(TypedDict):
    value: int | float | None
    note: str | None


class SnapshotTiles(TypedDict):
    in_flight: Tile
    landed: Tile
    hourly: list[HourPoint]
    first_try: Tile
    first_try_landed: int | None
    first_try_total: int | None
    cost: Tile
    runs_without_cost: int | None


class TileMetrics(TypedDict, total=False):
    landed: int
    hourly: list[HourPoint]
    first_try_landed: int
    first_try_total: int
    cost: float
    runs_without_cost: int


def header_state(snapshot: dict) -> HeaderState:
    """Derive a display-only state from the current liveness/attention data."""
    attention = snapshot.get("attention") or {}
    awaiting = attention.get("awaiting") or []
    needs_you = [
        stop for stop in awaiting
        if isinstance(stop, dict) and stop.get("label") == NEEDS_YOU
    ]
    requests = snapshot_runs.open_request_rows(snapshot)
    if requests or needs_you:
        request_count = len(requests)
        task_count = len(needs_you)
        if request_count and task_count:
            detail = (
                f"{request_count} request(s) and {task_count} task(s) "
                "waiting for your attention"
            )
        elif request_count:
            detail = f"{request_count} request(s) waiting for your attention"
        else:
            detail = f"{task_count} task(s) waiting for your attention"
        return {"label": "Waiting on you", "detail": detail}

    runs = snapshot.get("runs_all")
    if runs is None:
        runs = snapshot.get("runs")
    active = [run for run in runs or [] if _is_live_task(run, snapshot.get("now"))]
    if active:
        return {"label": "Running", "detail": f"{len(active)} task(s) in flight"}
    not_picked_up = [
        stop for stop in awaiting
        if isinstance(stop, dict) and stop.get("label") == NOT_PICKED_UP
    ]
    if not_picked_up:
        count = len(not_picked_up)
        return {"label": NOT_PICKED_UP, "detail": f"{count} task(s) not picked up"}
    return {"label": "Idle", "detail": "No tasks are running"}


def metric_tiles(
    snapshot: dict,
    plans: list[dict],
    metrics: TileMetrics | None = None,
) -> SnapshotTiles:
    """Build JSON-friendly tile values; unavailable bounded metrics are None.

    ``metrics`` may carry values computed by a caller using broader authoritative
    data (for example the web flow helpers). It contains no paths or I/O here.
    """
    metrics = metrics or {}
    runs = snapshot.get("runs_all")
    if runs is None:
        runs = snapshot.get("runs")
    running = sum(_is_live_task(run, snapshot.get("now")) for run in runs or [])
    wave_total = sum(len(plan.get("waves") or []) for plan in plans)
    current_wave = _current_wave(plans)
    flight_detail = f"{running} running · {len(plans)} plans"
    if current_wave is not None:
        flight_detail += f" · wave {current_wave}/{wave_total}"

    landed = metrics.get("landed")
    hourly = metrics.get("hourly")
    if hourly is None:
        hourly = [{"hour": None, "landed": None} for _ in range(24)]
    else:
        hourly = list(hourly)[-24:]
        hourly = ([{"hour": None, "landed": None}] * (24 - len(hourly))) + hourly

    first_landed = metrics.get("first_try_landed")
    first_total = metrics.get("first_try_total")
    first_pct = (100 * first_landed / first_total) if first_total else None
    cost = metrics.get("cost")
    missing_cost = metrics.get("runs_without_cost")
    cost_24h = cost if missing_cost is not None else None

    return {
        "in_flight": {"value": running, "note": flight_detail},
        "landed": {"value": landed, "note": None if landed is not None else "24-hour history unavailable from bounded reads"},
        "hourly": hourly,
        "first_try": {"value": first_pct, "note": None if first_pct is not None else "first-try history unavailable"},
        "first_try_landed": first_landed,
        "first_try_total": first_total,
        "cost": {"value": cost_24h, "note": None if cost_24h is not None else "24-hour cost history unavailable"},
        "runs_without_cost": missing_cost,
    }


def _current_wave(plans: list[dict]) -> int | None:
    for plan in plans:
        tasks = plan.get("tasks") or {}
        for index, wave in enumerate(plan.get("waves") or [], start=1):
            if any(tasks.get(task) in {"in_progress", "running"} for task in wave.get("tasks", [])):
                return index
    return None


def _value(record: object, key: str):
    return record.get(key) if isinstance(record, dict) else getattr(record, key, None)


def _is_live_task(run: object, now: float | None) -> bool:
    if _value(run, "status") not in {"running", "in_progress", "executing"}:
        return False
    if _value(run, "kind") not in (None, "task"):
        return False
    return isinstance(run, RunRow) and now is not None and not is_stale(run, now)
