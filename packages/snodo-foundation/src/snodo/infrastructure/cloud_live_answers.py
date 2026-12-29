"""Best-effort content-addressed uploads for live recon answers and task specs."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from urllib.parse import quote

import httpx

from snodo.infrastructure.paths import resolve_home

_logger = logging.getLogger(__name__)
MAX_ANSWER_CHARACTERS = 64_000
ANSWER_TRUNCATION_MARKER = "… [truncated]"
ANSWER_INTERFACE_VERSION = 14
_WAIT_BUDGET = 3.0
_CACHE_LIMIT = 5000
_lock = threading.Lock()
_in_flight: set[str] = set()
_retry_at: dict[str, float] = {}
_threads: list[threading.Thread] = []
_uploaded_cache: dict[str, tuple[tuple[int, int], frozenset[str]]] = {}
_uploaded_cache_lock = threading.Lock()


def truncate_answer(answer: str) -> str:
    """Cut an answer to the cloud limit, including the truncation marker."""
    if len(answer) <= MAX_ANSWER_CHARACTERS:
        return answer
    keep = MAX_ANSWER_CHARACTERS - len(ANSWER_TRUNCATION_MARKER)
    return answer[:keep] + ANSWER_TRUNCATION_MARKER


def answer_hash(answer: str) -> str | None:
    """Hash the uploaded form of an answer, or None for an empty answer."""
    if not answer:
        return None
    return hashlib.sha256(truncate_answer(answer).encode("utf-8")).hexdigest()


def _cache_path() -> Path:
    return resolve_home() / "cloud_live_answers.json"


def load_uploaded_hashes(
    path: Path,
    cache: dict[str, tuple[tuple[int, int], frozenset[str]]],
    cache_lock: threading.Lock,
) -> frozenset[str]:
    """Read accepted hashes from *path*, reusing a stat-validated memory copy."""
    key = str(path)
    try:
        stat = os.stat(path)
    except OSError:
        with cache_lock:
            cache.pop(key, None)
        return frozenset()
    stamp = (stat.st_mtime_ns, stat.st_size)
    with cache_lock:
        cached = cache.get(key)
        if cached is not None and cached[0] == stamp:
            return cached[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        hashes = data.get("hashes", [])
        result = frozenset(item for item in hashes if isinstance(item, str))
    except (OSError, ValueError, AttributeError, TypeError):
        result = frozenset()
    with cache_lock:
        cache[key] = (stamp, result)
    return result


def save_uploaded_hash(
    path: Path,
    digest: str,
    cache: dict[str, tuple[tuple[int, int], frozenset[str]]],
    cache_lock: threading.Lock,
) -> None:
    """Record one accepted hash in the bounded cache file at *path*."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        hashes = data.get("hashes", [])
    except (OSError, ValueError, AttributeError):
        hashes = []
    path.parent.mkdir(parents=True, exist_ok=True)
    hashes = [item for item in hashes if item != digest] + [digest]
    path.write_text(json.dumps({"hashes": hashes[-_CACHE_LIMIT:]}), encoding="utf-8")
    with cache_lock:
        cache.pop(str(path), None)


def _load_uploaded_hashes() -> frozenset[str]:
    return load_uploaded_hashes(_cache_path(), _uploaded_cache, _uploaded_cache_lock)


def is_uploaded(digest: str) -> bool:
    return digest in _load_uploaded_hashes()


def _mark_uploaded(digest: str) -> None:
    save_uploaded_hash(_cache_path(), digest, _uploaded_cache, _uploaded_cache_lock)


def upload_live_content(
    *,
    digest: str,
    text: str,
    base_url: str,
    api_key: str,
    path: str,
    label: str,
    logger: logging.Logger,
    mark_uploaded,
    retry_at,
    lock,
    in_flight,
    upload=httpx.put,
) -> None:
    """PUT one content-addressed text, remembering success or a 429 delay.

    Failures are logged by address and status or exception type only; the
    credential, the Authorization header and the body never reach the log.
    """
    url = f"{base_url.rstrip('/')}{path}/{quote(digest, safe='')}"
    display_url = url.replace(api_key, "[redacted]") if api_key else url
    try:
        response = upload(
            url, content=text.encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "text/plain; charset=utf-8",
            },
            timeout=10.0,
        )
        if 200 <= response.status_code < 300 or response.status_code == 409:
            mark_uploaded(digest)
        elif response.status_code == 429:
            delay = 1.0
            try:
                delay = max(0.0, float(response.json().get("retry_after", delay)))
            except (ValueError, TypeError, AttributeError):
                delay = 1.0
            with lock:
                retry_at[digest] = time.monotonic() + delay
        else:
            logger.warning(
                "%s upload failed: %s -> HTTP %s",
                label, display_url, response.status_code,
            )
    except Exception as exc:  # best effort; next call retries
        logger.warning(
            "%s upload failed: %s -> %s", label, display_url, type(exc).__name__,
        )
    finally:
        with lock:
            in_flight.discard(digest)


def schedule_live_upload(
    *,
    digest: str,
    text: str,
    base_url: str,
    api_key: str,
    is_uploaded,
    upload,
    lock,
    in_flight,
    retry_at,
    threads,
) -> str:
    """Upload *text* off-thread unless accepted, retrying or already running."""
    if is_uploaded(digest):
        return digest
    with lock:
        if time.monotonic() < retry_at.get(digest, 0.0):
            return digest
        if digest in in_flight:
            return digest
        in_flight.add(digest)

    def run() -> None:
        try:
            upload(digest, text, base_url, api_key)
        finally:
            with lock:
                in_flight.discard(digest)

    thread = threading.Thread(target=run, daemon=True)
    with lock:
        threads[:] = [item for item in threads if item.is_alive()]
        threads.append(thread)
    thread.start()
    return digest


def wait_for_threads(
    threads: list[threading.Thread],
    lock: threading.Lock,
    timeout: float = _WAIT_BUDGET,
) -> None:
    """Join tracked upload threads for at most *timeout* seconds."""
    try:
        budget = max(0.0, float(timeout))
    except (TypeError, ValueError):
        budget = _WAIT_BUDGET
    deadline = time.monotonic() + budget
    while True:
        with lock:
            threads[:] = [item for item in threads if item.is_alive()]
            if not threads:
                return
            thread = threads[0]
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        thread.join(timeout=remaining)


def schedule_upload(
    answer: str,
    base_url: str,
    api_key: str,
    interface_version: int | None = None,
) -> str | None:
    """Return an answer's hash and upload it under interface 14 or later."""
    if isinstance(interface_version, bool) or not isinstance(interface_version, int):
        return None
    if interface_version < ANSWER_INTERFACE_VERSION:
        return None
    digest = answer_hash(answer)
    if digest is None:
        return None
    return schedule_live_upload(
        digest=digest,
        text=truncate_answer(answer),
        base_url=base_url,
        api_key=api_key,
        is_uploaded=is_uploaded,
        upload=_upload,
        lock=_lock,
        in_flight=_in_flight,
        retry_at=_retry_at,
        threads=_threads,
    )


def _upload(digest: str, answer: str, base_url: str, api_key: str) -> None:
    upload_live_content(
        digest=digest,
        text=answer,
        base_url=base_url,
        api_key=api_key,
        path="/v1/live/answers",
        label="Live answer",
        logger=_logger,
        mark_uploaded=_mark_uploaded,
        retry_at=_retry_at,
        lock=_lock,
        in_flight=_in_flight,
        upload=httpx.put,
    )


def wait_for_uploads(timeout: float = _WAIT_BUDGET) -> None:
    """Wait at most *timeout* seconds for in-flight answer uploads."""
    wait_for_threads(_threads, _lock, timeout)


schedule_answer_upload = schedule_upload
upload_answer = schedule_upload
flush_uploads = wait_for_uploads
wait_for_pending_uploads = wait_for_uploads
wait_for_pending = wait_for_uploads
