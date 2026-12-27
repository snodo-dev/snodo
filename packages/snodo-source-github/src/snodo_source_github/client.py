"""Small credential-safe GitHub REST client for the intent source."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote

import httpx
from snodo.intent_sources.base import IntentSourceError, SourceItem

API_VERSION = "2022-11-28"
ACCEPT = "application/vnd.github+json"
REQUEST_TIMEOUT = 20.0
MAX_PER_PAGE = 100
MAX_PAGES = 100


class GithubClient:
    """GitHub issues REST client with an injectable transport for tests."""

    def __init__(
        self,
        api_url: str,
        token: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_url = api_url.rstrip("/")
        self._secrets: list[str] = [str(token)] if token else []
        headers = {
            "Accept": ACCEPT,
            "X-GitHub-Api-Version": API_VERSION,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self._client = httpx.Client(
            base_url=self.api_url,
            headers=headers,
            transport=transport,
            timeout=httpx.Timeout(REQUEST_TIMEOUT),
        )

    def list_issues(
        self,
        repository: str,
        labels: Sequence[str] | None,
        limit: int,
    ) -> list[SourceItem]:
        if limit <= 0:
            return []
        path = f"/repos/{quote(repository.strip('/'), safe='/')}/issues"
        items: list[SourceItem] = []
        page = 1
        while len(items) < limit and page <= MAX_PAGES:
            remaining = limit - len(items)
            params: dict[str, str | int] = {
                "state": "open",
                "sort": "updated",
                "direction": "desc",
                "per_page": min(MAX_PER_PAGE, remaining),
                "page": page,
            }
            if labels:
                params["labels"] = ",".join(labels)
            payload = self._request(path, params)
            if not isinstance(payload, list) or not payload:
                break
            for issue in payload:
                if not isinstance(issue, Mapping) or "pull_request" in issue:
                    continue
                items.append(self._item(issue))
                if len(items) >= limit:
                    break
            page += 1
        return items

    def close(self) -> None:
        self._client.close()

    def _item(self, issue: Mapping[str, Any]) -> SourceItem:
        user = issue.get("user")
        author = user.get("login") if isinstance(user, Mapping) else None
        return SourceItem(
            external_id=str(issue.get("number", "")),
            title=str(issue.get("title") or ""),
            body=str(issue.get("body") or ""),
            url=str(issue.get("html_url") or ""),
            updated_at=str(issue.get("updated_at") or ""),
            author=str(author) if author is not None else None,
            author_role=(
                str(issue["author_association"])
                if issue.get("author_association") is not None
                else None
            ),
        )

    def _redact(self, text: str) -> str:
        for secret in self._secrets:
            if secret:
                text = text.replace(secret, "[redacted]")
        return text

    def _detail(self, response: httpx.Response) -> str:
        detail = ""
        try:
            payload = response.json()
            if isinstance(payload, Mapping):
                detail = str(payload.get("message", ""))
        except (ValueError, AttributeError):
            detail = ""
        if not detail:
            detail = response.text.strip()
        if not detail:
            detail = response.reason_phrase or ""
        detail = self._redact(detail)
        return detail[:200]

    def _is_rate_limited(self, response: httpx.Response) -> bool:
        if response.status_code not in (403, 429):
            return False
        return (
            response.headers.get("X-RateLimit-Remaining") == "0"
            or "Retry-After" in response.headers
        )

    def _request(self, path: str, params: Mapping[str, str | int]) -> Any:
        try:
            response = self._client.get(path, params=params)
        except httpx.HTTPError:
            raise IntentSourceError("GitHub request failed (network error)") from None
        if not response.is_success:
            if self._is_rate_limited(response):
                raise IntentSourceError(
                    f"GitHub rate limit was reached (HTTP {response.status_code})"
                )
            detail = self._detail(response)
            suffix = f": {detail}" if detail else ""
            raise IntentSourceError(
                self._redact(
                    f"GitHub request failed (HTTP {response.status_code}){suffix}"
                )
            )
        if not response.content:
            return []
        try:
            return response.json()
        except ValueError:
            return []
