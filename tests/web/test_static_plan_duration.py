"""Exercise plan duration formatting without a browser or network."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "snodo/web/static/plan-duration.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js is not installed")


def run_harness(expression):
    harness = """
    process.env.TZ = 'UTC';
    global.window = {snodoPlan: {existing: true}};
    eval(process.argv[1]);
    if (!window.snodoPlan.existing) throw Error('namespace overwritten');
    console.log(JSON.stringify(eval(process.argv[2])));
    """
    result = subprocess.run(
        [NODE, "-e", harness, SCRIPT.read_text(), expression],
        check=True, capture_output=True, text=True,
    )
    return json.loads(result.stdout)


def test_format_durations():
    assert run_harness("[0, 0.6, 45, 59, 60, 840, 3599, 3600, 4320, 7200, 7199].map(window.snodoPlan.duration.format)") == [
        "0 s", "1 s", "45 s", "59 s", "1 min", "14 min", "60 min",
        "1 h", "1 h 12 min", "2 h", "2 h",
    ]


def test_format_invalid_values():
    assert run_harness("[null, NaN, Infinity, -Infinity, -1, '60', undefined, {}, true].map(window.snodoPlan.duration.format)") == [""] * 9


def test_clock():
    assert run_harness("[0, 60, 43200, 86399, -60].map(window.snodoPlan.duration.clock)") == [
        "00:00", "00:01", "12:00", "23:59", "23:59",
    ]


def test_clock_invalid_values():
    assert run_harness("[null, NaN, Infinity, -Infinity, '0', undefined, {}, 1e100].map(window.snodoPlan.duration.clock)") == [""] * 8
