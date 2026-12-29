"""Full recon answer references for the ``recon_completed`` audit event.

Under cloud sync and a lease advertising interface 14 or later, each agent's
answer is uploaded once by content hash and the completion event names the
hash. Under any other condition the event stays exactly as before and nothing
is uploaded. Failures here are best-effort and never fail the recon or event.
"""

from __future__ import annotations

import logging

_logger = logging.getLogger(__name__)

ANSWER_INTERFACE_VERSION = 14
_UPLOAD_WAIT_SECONDS = 2.0


def _lease_supports_answers() -> bool:
    """Return whether the cached lease advertises interface 14 or later."""
    try:
        from snodo.infrastructure import cloud_lease

        lease = cloud_lease.get_current_lease()
    except Exception:
        return False
    if lease is None:
        return False
    version = getattr(lease, "interface_version", None)
    if version is None:
        return False
    try:
        return int(version) >= ANSWER_INTERFACE_VERSION
    except (TypeError, ValueError):
        return False


def schedule_upload(answer: str, base_url: str, api_key: str,
                    interface_version: int | None = None) -> str | None:
    """Upload one answer through the shared content-addressed helper."""
    from snodo.infrastructure import cloud_live_answers

    return cloud_live_answers.schedule_upload(
        answer, base_url, api_key, interface_version,
    )


def wait_for_uploads(timeout: float = _UPLOAD_WAIT_SECONDS) -> None:
    """Wait a short, bounded time for running answer uploads."""
    try:
        from snodo.infrastructure import cloud_live_answers

        cloud_live_answers.wait_for_uploads(timeout)
    except Exception:
        _logger.debug("Could not wait for recon answer uploads", exc_info=True)


def _delivery_suppressed(project_root: str, session_id: str, audit_log) -> bool:
    """Honor the existing mock and benchmark exclusion for uploads."""
    try:
        from snodo.infrastructure import cloud_delivery

        if cloud_delivery.cloud_delivery_skip_reason(audit_log, session_id=session_id):
            return True
    except Exception:
        _logger.debug("Could not check cloud delivery suppression", exc_info=True)
    try:
        from snodo.infrastructure import cloud_live_specs

        if cloud_live_specs.delivery_suppressed(project_root, session_id):
            return True
    except Exception:
        _logger.debug("Could not check live spec delivery suppression", exc_info=True)
    return False


def _upload_target() -> tuple[str, str]:
    """Resolve the live base URL and bearer credential for answer uploads."""
    try:
        from snodo.config import ConfigManager, get_cloud_liveness_url

        config = ConfigManager().load()
    except Exception:
        config = {}
    try:
        base_url = get_cloud_liveness_url(config)
    except Exception:
        base_url = ""
    try:
        from snodo.infrastructure.cloud_credentials import safe_cloud_sync_credential

        api_key, _oauth = safe_cloud_sync_credential(config)
    except Exception:
        api_key = None
    if not api_key and isinstance(config, dict):
        cloud = config.get("cloud")
        if isinstance(cloud, dict) and isinstance(cloud.get("api_key"), str):
            api_key = cloud["api_key"].strip()
    return base_url or "", api_key or ""


def _result_field(result, key, default=None):
    if isinstance(result, dict):
        return result.get(key, default)
    return getattr(result, key, default)


def completion_answers(results, project_root: str, session_id: str = "",
                       audit_log=None) -> list[dict] | None:
    """Return the bounded answer references for a completion event.

    Returns ``None`` when sync is off, no current lease accepts interface 14,
    or delivery is suppressed for mock or benchmark runs. Otherwise returns
    one ``{lane, model, answer_hash}`` entry per agent in lane order, where a
    failed or empty answer has ``answer_hash`` null and is not uploaded.
    """
    try:
        from snodo.infrastructure import cloud_sync

        if not cloud_sync._should_sync():
            return None
        if not _lease_supports_answers():
            return None
        if _delivery_suppressed(project_root, session_id, audit_log):
            return None
        base_url, api_key = _upload_target()
        items = []
        for position, result in enumerate(results or []):
            lane = _result_field(result, "lane")
            if isinstance(lane, bool) or not isinstance(lane, int):
                lane = position
            model = _result_field(result, "model", "") or ""
            answer = _result_field(result, "result")
            error = _result_field(result, "error")
            digest = None
            if not error and isinstance(answer, str) and answer.strip():
                try:
                    digest = schedule_upload(
                        answer, base_url, api_key, ANSWER_INTERFACE_VERSION,
                    )
                except Exception:
                    _logger.debug("Could not schedule recon answer upload", exc_info=True)
                    digest = None
            items.append({
                "lane": lane,
                "model": model,
                "answer_hash": digest,
            })
        items.sort(key=lambda item: item["lane"])
        return items
    except Exception:
        _logger.debug("Could not build recon answer references", exc_info=True)
        return None


def add_answers(event_data: dict, results, project_root: str,
                session_id: str = "", audit_log=None) -> dict:
    """Attach ``answers`` to *event_data* only when the contract allows it."""
    try:
        answers = completion_answers(results, project_root, session_id, audit_log)
        if answers is not None:
            event_data["answers"] = answers
    except Exception:
        _logger.debug("Recon answers omitted from completion event", exc_info=True)
    return event_data
