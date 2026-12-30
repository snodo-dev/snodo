"""Error lines survive shortening of failed-test output.

FILE: tests/engine/test_quality_output_errors.py
"""

from snodo.validators.quality import QualityValidator


def _validator():
    return QualityValidator.__new__(QualityValidator)


def test_keyerror_behind_long_list_of_warnings_is_kept():
    output = (
        "warning: deprecated option\n" * 200
        + "E   KeyError: 'sess_now_e2e'\n"
        + "warning: trailing noise\n" * 200
    )

    tail = _validator()._output_tail(output, "")

    assert "E   KeyError: 'sess_now_e2e'" in tail
    assert len(tail) <= 1500


def test_missing_folder_error_is_kept():
    output = (
        "collecting tests...\n" * 100
        + "E   FileNotFoundError: [Errno 2] No such file or directory: 'site'\n"
        + "more noisy output\n" * 100
    )

    tail = _validator()._output_tail(output, "")

    assert "FileNotFoundError: [Errno 2] No such file or directory: 'site'" in tail
    assert len(tail) <= 1500


def test_forty_failed_test_names_do_not_crowd_out_the_error():
    failed = "\n".join(
        f"FAILED tests/test_many.py::test_case_{i} - assert False"
        for i in range(40)
    )
    output = failed + "\nE   AssertionError: expected 1\n"

    tail = _validator()._output_tail(output, "")

    assert "E   AssertionError: expected 1" in tail
    assert len(tail) <= 1500


def test_repeated_error_is_kept_once():
    output = (
        "E   KeyError: 'sess_now_e2e'\n" * 20
        + "FAILED tests/test_many.py::test_case - KeyError\n" * 40
        + "context line\n" * 100
    )

    tail = _validator()._output_tail(output, "")

    assert tail.count("E   KeyError: 'sess_now_e2e'") == 1
    assert len(tail) <= 1500


def test_javascript_runner_error_is_kept():
    output = (
        "  ✗ renders the dashboard\n" * 100
        + "  TypeError: Cannot read properties of undefined (reading 'user')\n"
        + "      at render (src/dashboard.js:42:13)\n" * 100
    )

    tail = _validator()._output_tail(output, "")

    assert "TypeError: Cannot read properties of undefined (reading 'user')" in tail
    assert len(tail) <= 1500


def test_short_output_stays_whole():
    output = "E   KeyError: 'sess_now_e2e'\n1 failed in 0.12s"

    assert _validator()._output_tail(output, "") == output
