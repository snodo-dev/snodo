"""Status-code classification for validator provider errors."""

import pytest

from snodo.validators.llm_provider_errors import _is_transient_error


class StatusError(Exception):
    def __init__(self, status_code):
        self.status_code = status_code


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504, 520, 521, 522, 523, 524, 599])
def test_transient_status_codes(status):
    assert _is_transient_error(StatusError(status))


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422, 499, 600, "500"])
def test_non_transient_status_codes(status):
    assert not _is_transient_error(StatusError(status))


def test_error_without_status_is_not_transient():
    assert not _is_transient_error(Exception("provider error"))
