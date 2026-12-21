"""Run records use the same cloud credentials as audit sync."""

from unittest.mock import patch

import pytest

from snodo.infrastructure.cloud_lease import CloudLease
from snodo.infrastructure.cloud_runs import send_run_record


@pytest.mark.parametrize("oauth", [True, False], ids=["oauth", "api-key"])
def test_send_with_resolved_credential(oauth, caplog):
    credential = "secret-cloud-credential"
    config = {"cloud": {"sync_enabled": True, "api_url": "https://api.snodo.test/v1"}}
    if not oauth:
        config["cloud"]["api_key"] = credential
    lease = CloudLease("lease-1", "lease-token", 9_999_999_999.0)
    with patch("snodo.infrastructure.cloud_runs.safe_cloud_sync_credential", return_value=(credential, oauth)) as resolve, \
            patch("snodo.infrastructure.cloud_runs.get_admission_lease", return_value=lease) as request_lease, \
            patch("snodo.infrastructure.cloud_runs.httpx.post") as post:
        post.return_value.status_code = 204
        result = send_run_record({"task_id": "task-1"}, config)

    assert result is True
    resolve.assert_called_once_with(config)
    assert request_lease.call_args.args[0] == credential
    assert request_lease.call_args.kwargs["oauth"] is oauth
    assert request_lease.call_args.kwargs["config"] is config
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer lease-token"
    assert credential not in repr(post.call_args)
    assert credential not in caplog.text
    assert credential not in repr(result)


@pytest.mark.parametrize("enabled,credential", [(False, "secret"), (True, None)])
def test_disabled_or_missing_credential_does_not_send(enabled, credential):
    config = {"cloud": {"sync_enabled": enabled}}
    with patch("snodo.infrastructure.cloud_runs.safe_cloud_sync_credential", return_value=(credential, True)) as resolve, \
            patch("snodo.infrastructure.cloud_runs.get_admission_lease") as request_lease, \
            patch("snodo.infrastructure.cloud_runs.httpx.post") as post:
        assert send_run_record({}, config) is False
    if not enabled:
        resolve.assert_not_called()
    request_lease.assert_not_called()
    post.assert_not_called()


@pytest.mark.parametrize("failure", ["lease", "post"])
def test_exception_cannot_leak_credential(failure, caplog):
    credential = "secret-cloud-credential"
    config = {"cloud": {"sync_enabled": True}}
    lease = CloudLease("lease-1", "lease-token", 9_999_999_999.0)
    with patch("snodo.infrastructure.cloud_runs.safe_cloud_sync_credential", return_value=(credential, True)), \
            patch("snodo.infrastructure.cloud_runs.get_admission_lease", return_value=lease) as request_lease, \
            patch("snodo.infrastructure.cloud_runs.httpx.post") as post, \
            patch("snodo.infrastructure.cloud_runs.time.sleep"):
        (request_lease if failure == "lease" else post).side_effect = RuntimeError(credential)
        result = send_run_record({}, config)
    assert result is False
    assert credential not in caplog.text
    assert credential not in repr(result)
