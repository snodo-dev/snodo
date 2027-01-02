"""Failing test names survive shortening for test tools other than pytest.

FILE: tests/validators/test_failing_lines.py
"""

import re

import pytest
from snodo.validators.failing_lines import (
    is_failing_test_line,
    strip_color_codes,
)
from snodo.validators.quality import QualityValidator


def _validator():
    return QualityValidator.__new__(QualityValidator)


def _with_noise(failure_lines):
    before = [f"  collecting or running case {i} ... ok" for i in range(150)]
    after = [f"  unrelated output line {i}" for i in range(150)]
    return "\n".join(before + failure_lines + after)


TOOL_OUTPUTS = [
    (
        "vitest",
        [
            " FAIL  src/dashboard.test.ts > Dashboard > renders dashboard",
            " FAIL  src/list.test.ts > List > handles empty list",
        ],
        ["renders dashboard", "handles empty list"],
    ),
    (
        "jest",
        [
            "  ● Dashboard › renders dashboard",
            "  ✕ handles empty list (3 ms)",
        ],
        ["renders dashboard", "handles empty list"],
    ),
    (
        "node-tap",
        [
            "not ok 1 - renders dashboard",
            "not ok 2 - handles empty list",
        ],
        ["renders dashboard", "handles empty list"],
    ),
    (
        "mocha",
        [
            "  1) Dashboard",
            "       renders dashboard:",
            "  2) List",
            "       handles empty list:",
        ],
        ["renders dashboard", "handles empty list"],
    ),
    (
        "go-test",
        [
            "--- FAIL: TestRendersDashboard (0.00s)",
            "--- FAIL: TestHandlesEmptyList (0.00s)",
        ],
        ["TestRendersDashboard", "TestHandlesEmptyList"],
    ),
    (
        "cargo-test",
        [
            "test dashboard::tests::renders_dashboard ... FAILED",
            "test list::tests::handles_empty_list ... FAILED",
        ],
        ["renders_dashboard", "handles_empty_list"],
    ),
    (
        "maven-junit",
        [
            "[ERROR] com.example.DashboardTest.testRendersDashboard -- Time elapsed: 0.01 s <<< FAILURE!",
            "[ERROR] com.example.ListTest.testHandlesEmptyList -- Time elapsed: 0.02 s <<< FAILURE!",
        ],
        ["testRendersDashboard", "testHandlesEmptyList"],
    ),
    (
        "gradle-junit",
        [
            "com.example.DashboardTest > testRendersDashboard() FAILED",
            "com.example.ListTest > testHandlesEmptyList() FAILED",
        ],
        ["testRendersDashboard", "testHandlesEmptyList"],
    ),
    (
        "dotnet-test",
        [
            "  Failed Dashboard.Tests.TestRendersDashboard [3 ms]",
            "  Failed List.Tests.TestHandlesEmptyList [2 ms]",
        ],
        ["TestRendersDashboard", "TestHandlesEmptyList"],
    ),
    (
        "rspec",
        [
            "  1) Dashboard renders the dashboard",
            "  2) List handles the empty list",
        ],
        ["renders the dashboard", "handles the empty list"],
    ),
    (
        "phpunit",
        [
            "1) Tests\\DashboardTest::testRendersDashboard",
            "2) Tests\\ListTest::testHandlesEmptyList",
        ],
        ["testRendersDashboard", "testHandlesEmptyList"],
    ),
]


@pytest.mark.parametrize(
    ("tool", "failure_lines", "names"),
    TOOL_OUTPUTS,
    ids=[row[0] for row in TOOL_OUTPUTS],
)
def test_each_tool_keeps_both_failing_test_names(tool, failure_lines, names):
    output = _with_noise(failure_lines)

    tail = _validator()._output_tail(output, "")

    assert len(tail) <= 1500
    for name in names:
        assert name in tail, f"{tool} lost failing test name {name!r}"


def test_node_spec_reporter_symbol_is_kept():
    output = _with_noise(
        ["✖ renders dashboard (1.2ms)", "✖ handles empty list (0.8ms)"]
    )

    tail = _validator()._output_tail(output, "")

    assert "renders dashboard" in tail
    assert "handles empty list" in tail
    assert len(tail) <= 1500


def test_colour_codes_do_not_hide_a_failing_line_and_are_removed():
    colored_lines = [
        "\x1b[31m FAIL  src/dashboard.test.ts > renders dashboard\x1b[39m",
        "\x1b[1;31m FAIL  src/list.test.ts > handles empty list\x1b[0m",
    ]
    output = _with_noise(colored_lines)

    tail = _validator()._output_tail(output, "")

    assert "renders dashboard" in tail
    assert "handles empty list" in tail
    assert "\x1b[" not in tail
    assert strip_color_codes("\x1b[31mFAIL\x1b[0m") == "FAIL"


def test_first_failure_reason_is_kept_with_the_names():
    output = _with_noise(
        [
            " FAIL  src/dashboard.test.ts > renders dashboard",
            "AssertionError: expected 2 to be 3",
            " FAIL  src/list.test.ts > handles empty list",
        ]
    )

    tail = _validator()._output_tail(output, "")

    assert "AssertionError: expected 2 to be 3" in tail
    assert "renders dashboard" in tail
    assert "handles empty list" in tail
    assert len(tail) <= 1500


def test_phpunit_failure_reason_is_kept():
    output = _with_noise(
        [
            "1) Tests\\DashboardTest::testRendersDashboard",
            "Failed asserting that 2 matches expected 3.",
            "2) Tests\\ListTest::testHandlesEmptyList",
        ]
    )

    tail = _validator()._output_tail(output, "")

    assert "Failed asserting that 2 matches expected 3." in tail
    assert "testRendersDashboard" in tail
    assert "testHandlesEmptyList" in tail


def test_overflowing_failing_tests_report_how_many_were_left_out():
    total = 80
    failure_lines = [f"  ✕ failing case {i:02d} has a long descriptive name" for i in range(total)]
    output = _with_noise(failure_lines)

    tail = _validator()._output_tail(output, "")

    match = re.search(r"(\d+) more failing tests? left out", tail)
    assert match, tail
    left_out = int(match.group(1))
    kept = sum(
        1
        for line in tail.splitlines()
        if line.strip().startswith("✕ failing case")
    )
    assert left_out > 0
    assert kept + left_out == total
    assert len(tail) <= 1500


def test_pytest_failure_lines_are_shortened_as_before():
    output = _with_noise(
        [
            "FAILED tests/test_dashboard.py::test_renders - AssertionError: expected 2 to be 3",
            "FAILED tests/test_list.py::test_empty - AssertionError: expected 1 to be 2",
        ]
    )

    tail = _validator()._output_tail(output, "")

    assert "FAILED tests/test_dashboard.py::test_renders - AssertionError: expected 2 to be 3" in tail
    assert "FAILED tests/test_list.py::test_empty - AssertionError: expected 1 to be 2" in tail
    assert len(tail) <= 1500


@pytest.mark.parametrize(
    "line",
    [
        "Tests  1 failed | 5 passed (6)",
        "Tests:       2 failed, 3 passed, 5 total",
        "[ERROR] Tests run: 2, Failures: 1, Errors: 0, Skipped: 0 <<< FAILURE! - in FooTest",
        "  ✓ does not fail",
        "  ✔ test_does_not_fail",
        "ok 1 - handles failure gracefully",
        "ok 1 - skipped failure # SKIP",
        "--- PASS: TestDoesNotFail (0.00s)",
        "test tests::does_not_fail ... ok",
        "com.example.FooTest > doesNotFail() PASSED",
        "  Passed DoesNotFail [1 ms]",
        "PASS src/should_fail.test.js",
    ],
)
def test_count_or_passing_lines_are_not_failing_test_lines(line):
    assert not is_failing_test_line(line)


def test_count_line_and_passing_fail_named_line_are_not_kept_as_failures():
    output = "\n".join(
        [
            "Tests  1 failed | 5 passed (6)",
            "  ✓ does not fail",
            *[f"noise line {i}" for i in range(400)],
        ]
    )

    tail = _validator()._output_tail(output, "")

    assert "Tests  1 failed | 5 passed (6)" not in tail
    assert "does not fail" not in tail
    assert len(tail) <= 1500


def test_short_output_is_returned_whole_without_colours():
    output = "\x1b[32m2 passed\x1b[0m"
    assert _validator()._output_tail(output, "") == "2 passed"


@pytest.mark.parametrize(
    ("names", "reason", "location", "summary"),
    [
        ([" FAIL  src/a.test.ts > first", " FAIL  src/b.test.ts > second"],
         "AssertionError: expected 1 to be 2", " ❯ src/b.test.ts:12:4",
         " Test Files  2 failed | 3 passed (5)"),
        (["FAILED tests/test_a.py::test_first", "FAILED tests/test_b.py::test_second"],
         "E   AssertionError: expected 1 to be 2", "tests/test_b.py:12: AssertionError",
         "===== 2 failed, 3 passed in 1.00s ====="),
        (["not ok 1 - first", "not ok 2 - second"],
         "AssertionError: expected 1 to be 2", "    at tests/b.test.js:12:4",
         "Tests  2 failed | 3 passed"),
    ],
    ids=["vitest", "pytest", "node-test"],
)
def test_names_and_diagnostics_precede_expected_errors(names, reason, location, summary):
    noise = [f'{{"event":"container_failure","error":"Error: expected {i}"}}' for i in range(200)]
    noise += [f"fetchTasks: error querying task_index: Error: D1 unavailable {i}" for i in range(200)]
    output = "\n".join(noise + [names[0], names[1], reason, location, summary, names[0]])

    tail = _validator()._output_tail(output, "")

    assert tail.splitlines()[:2] == names
    assert tail.count(names[0]) == 1
    assert tail.index(reason) < tail.index(noise[0])
    assert tail.index(location) < tail.index(noise[0])
    assert tail.index(summary) < tail.index(noise[0])
    assert len(tail) <= 1500


def test_unknown_runner_preserves_legacy_error_priority():
    errors = [f"error: expected log {i}" for i in range(200)]
    tail = _validator()._output_tail("\n".join(errors + ["unrecognized result"]), "")
    assert tail.startswith(errors[0])
    assert len(tail) <= 1500


def test_pytest_traceback_before_failure_summary_is_prioritized():
    noise = [f"error: expected {i}" for i in range(200)]
    output = "\n".join(noise + [
        "________________________ test_first ________________________",
        "E   AssertionError: actual != expected",
        "tests/test_a.py:42: AssertionError",
        "FAILED tests/test_a.py::test_first - AssertionError",
        "===== 1 failed in 1.00s =====",
    ])
    tail = _validator()._output_tail(output, "")
    assert tail.startswith("FAILED tests/test_a.py::test_first")
    assert tail.index("E   AssertionError") < tail.index(noise[0])
    assert tail.index("tests/test_a.py:42") < tail.index(noise[0])


def test_overflow_keeps_related_reason_after_names_and_omission_count():
    names = [f"FAILED tests/test_many.py::test_case_{i} - assert False" for i in range(40)]
    reason = "E   AssertionError: expected 1"
    output = "\n".join(names + [reason])

    tail = _validator()._output_tail(output, "")

    marker = re.search(r"(\d+) more failing tests? left out", tail)
    assert marker
    kept = [line for line in tail.splitlines() if line.startswith("FAILED ")]
    assert kept == names[:len(kept)]
    assert len(kept) + int(marker.group(1)) == len(names)
    assert tail.index(reason) > marker.end()
    assert len(tail) <= 1500
