"""GitHub issues intent source plugin."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from snodo.intent_sources import IntentSource, IntentSourceError, SourceItem

from .client import GithubClient
from .settings import GithubSourceSettings, parse_settings


class GithubIssuesSource(IntentSource):
    """List the open issues of a configured GitHub repository."""

    operations = frozenset({"pull"})

    def __init__(self, project_root: str | Path, config: Mapping[str, Any]) -> None:
        super().__init__(project_root, config)
        self.settings: GithubSourceSettings = parse_settings(config)
        self._github: GithubClient | None = None

    def _client(self) -> GithubClient:
        if self._github is None:
            token = self.settings.resolve_token()
            self._github = GithubClient(self.settings.api_url, token=token)
        return self._github

    def list_items(self, limit: int) -> list[SourceItem]:
        try:
            return self._client().list_issues(
                self.settings.repository, self.settings.labels, limit
            )
        except IntentSourceError:
            raise
        except Exception as exc:
            raise IntentSourceError(
                f"GitHub issues request failed: {type(exc).__name__}"
            ) from exc
