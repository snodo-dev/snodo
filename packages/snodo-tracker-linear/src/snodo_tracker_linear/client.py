"""Small credential-safe Linear GraphQL client for the tracker plugin."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal

import httpx
from snodo.trackers.base import TrackerError

DEFAULT_ENDPOINT = "https://api.linear.app/graphql"
REQUEST_TIMEOUT = 20.0
PAGE_SIZE = 50
MAX_PAGES = 100
MAX_RETRIES = 3
DEFAULT_RETRY_AFTER = 1.0
MAX_RETRY_AFTER = 60.0
DEFAULT_LABEL_COLOR = "#5E6AD2"

AuthKind = Literal["api_key", "oauth"]

TEAMS_QUERY = """
query Teams($first: Int!, $after: String) {
  teams(first: $first, after: $after) {
    nodes {
      id
      key
      states(first: $first) {
        nodes { id name type }
        pageInfo { hasNextPage endCursor }
      }
    }
    pageInfo { hasNextPage endCursor }
  }
}
"""

TEAM_STATES_QUERY = """
query TeamStates($id: String!, $first: Int!, $after: String) {
  team(id: $id) {
    states(first: $first, after: $after) {
      nodes { id name type }
      pageInfo { hasNextPage endCursor }
    }
  }
}
"""

ISSUES_BY_LABEL_QUERY = """
query IssuesByLabel($label: String!, $first: Int!, $after: String) {
  issues(
    filter: { labels: { name: { eq: $label } } }
    first: $first
    after: $after
  ) {
    nodes { id identifier url }
    pageInfo { hasNextPage endCursor }
  }
}
"""

ISSUE_LABELS_QUERY = """
query IssueLabels($name: String!, $first: Int!, $after: String) {
  issueLabels(
    filter: { name: { eq: $name } }
    first: $first
    after: $after
  ) {
    nodes { id name }
    pageInfo { hasNextPage endCursor }
  }
}
"""

ISSUE_LABEL_CREATE_MUTATION = """
mutation IssueLabelCreate($input: IssueLabelCreateInput!) {
  issueLabelCreate(input: $input) {
    success
    issueLabel { id }
  }
}
"""

ISSUE_CREATE_MUTATION = """
mutation IssueCreate($input: IssueCreateInput!) {
  issueCreate(input: $input) {
    success
    issue { id identifier url }
  }
}
"""

ISSUE_UPDATE_MUTATION = """
mutation IssueUpdate($id: String!, $input: IssueUpdateInput!) {
  issueUpdate(id: $id, input: $input) {
    success
    issue { id identifier url }
  }
}
"""

ISSUE_QUERY = """
query Issue($id: String!) {
  issue(id: $id) {
    title
    description
    url
    state { id name }
  }
}
"""

ATTACHMENT_CREATE_MUTATION = """
mutation AttachmentCreate($input: AttachmentCreateInput!) {
  attachmentCreate(input: $input) {
    success
    attachment { id }
  }
}
"""


class LinearError(TrackerError):
    """A Linear operation failed without retaining request credentials."""


class LinearClient:
    """Linear GraphQL client with injectable transport and sleep for tests."""

    def __init__(
        self,
        token: str,
        auth_kind: AuthKind,
        endpoint: str = DEFAULT_ENDPOINT,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if auth_kind not in ("api_key", "oauth"):
            raise ValueError("auth_kind must be 'api_key' or 'oauth'")
        self.endpoint = endpoint
        self._secrets: list[str] = [str(token)]
        self._sleep = sleep
        authorization = f"Bearer {token}" if auth_kind == "oauth" else str(token)
        self._client = httpx.Client(
            headers={
                "Authorization": authorization,
                "Content-Type": "application/json",
            },
            transport=transport,
            timeout=httpx.Timeout(REQUEST_TIMEOUT),
        )

    def find_team(self, key: str) -> dict[str, Any]:
        """Return the matching team's id and workflow states."""
        after: str | None = None
        for _ in range(MAX_PAGES):
            data = self._graphql("find team", TEAMS_QUERY, {"first": PAGE_SIZE, "after": after})
            connection = data.get("teams") or {}
            for node in connection.get("nodes") or []:
                if str(node.get("key", "")).casefold() != key.casefold():
                    continue
                team_id = str(node["id"])
                states_connection = node.get("states") or {}
                states = self._state_nodes(states_connection)
                page_info = states_connection.get("pageInfo") or {}
                state_after = page_info.get("endCursor")
                while page_info.get("hasNextPage") and state_after:
                    state_data = self._graphql(
                        "find team states",
                        TEAM_STATES_QUERY,
                        {"id": team_id, "first": PAGE_SIZE, "after": str(state_after)},
                    )
                    team = state_data.get("team") or {}
                    states_connection = team.get("states") or {}
                    states.extend(self._state_nodes(states_connection))
                    page_info = states_connection.get("pageInfo") or {}
                    state_after = page_info.get("endCursor")
                return {"id": team_id, "states": states}
            page_info = connection.get("pageInfo") or {}
            cursor = page_info.get("endCursor")
            if not page_info.get("hasNextPage") or not cursor:
                break
            after = str(cursor)
        raise self._error(f"find team: team {key!r} not found")

    def find_issue_by_label(self, label: str) -> dict[str, str] | None:
        """Return the first issue carrying ``label``, or None."""
        after: str | None = None
        for _ in range(MAX_PAGES):
            data = self._graphql(
                "find issue by label",
                ISSUES_BY_LABEL_QUERY,
                {"label": label, "first": PAGE_SIZE, "after": after},
            )
            connection = data.get("issues") or {}
            for node in connection.get("nodes") or []:
                return {
                    "id": str(node["id"]),
                    "identifier": str(node["identifier"]),
                    "url": str(node["url"]),
                }
            page_info = connection.get("pageInfo") or {}
            cursor = page_info.get("endCursor")
            if not page_info.get("hasNextPage") or not cursor:
                break
            after = str(cursor)
        return None

    def ensure_label(self, team_id: str, name: str) -> str:
        """Return the id of the named label, creating it for the team if absent."""
        after: str | None = None
        for _ in range(MAX_PAGES):
            data = self._graphql(
                "find label",
                ISSUE_LABELS_QUERY,
                {"name": name, "first": PAGE_SIZE, "after": after},
            )
            connection = data.get("issueLabels") or {}
            for node in connection.get("nodes") or []:
                if str(node.get("name", "")) == name:
                    return str(node["id"])
            page_info = connection.get("pageInfo") or {}
            cursor = page_info.get("endCursor")
            if not page_info.get("hasNextPage") or not cursor:
                break
            after = str(cursor)
        data = self._graphql(
            "create label",
            ISSUE_LABEL_CREATE_MUTATION,
            {
                "input": {
                    "name": name,
                    "color": DEFAULT_LABEL_COLOR,
                    "teamId": team_id,
                }
            },
        )
        payload = self._require_success("create label", data, "issueLabelCreate")
        label = payload.get("issueLabel") or {}
        if not label.get("id"):
            raise self._error("create label: response did not include a label id")
        return str(label["id"])

    def create_issue(
        self,
        team_id: str,
        title: str,
        description: str,
        parent_id: str | None = None,
        label_ids: Sequence[str] = (),
        state_id: str | None = None,
    ) -> dict[str, str]:
        """Create an issue and return its id, identifier and url."""
        payload: dict[str, Any] = {
            "teamId": team_id,
            "title": title,
            "description": description,
        }
        if parent_id is not None:
            payload["parentId"] = parent_id
        if label_ids:
            payload["labelIds"] = list(label_ids)
        if state_id is not None:
            payload["stateId"] = state_id
        data = self._graphql("create issue", ISSUE_CREATE_MUTATION, {"input": payload})
        result = self._require_success("create issue", data, "issueCreate")
        return self._issue_reference("create issue", result.get("issue"))

    def update_issue(
        self,
        issue_id: str,
        title: str | None = None,
        description: str | None = None,
        state_id: str | None = None,
    ) -> None:
        """Update only the supplied fields on an issue."""
        payload: dict[str, Any] = {}
        if title is not None:
            payload["title"] = title
        if description is not None:
            payload["description"] = description
        if state_id is not None:
            payload["stateId"] = state_id
        data = self._graphql(
            "update issue",
            ISSUE_UPDATE_MUTATION,
            {"id": issue_id, "input": payload},
        )
        self._require_success("update issue", data, "issueUpdate")

    def read_issue(self, issue_id: str) -> dict[str, Any]:
        """Return an issue's title, description, url and state."""
        data = self._graphql("read issue", ISSUE_QUERY, {"id": issue_id})
        issue = data.get("issue")
        if not isinstance(issue, Mapping):
            raise self._error("read issue: issue not found")
        state = issue.get("state")
        state_payload = {
            "id": str(state.get("id", "")) if isinstance(state, Mapping) else "",
            "name": str(state.get("name", "")) if isinstance(state, Mapping) else "",
        }
        return {
            "title": str(issue.get("title", "")),
            "description": issue.get("description"),
            "url": str(issue.get("url", "")),
            "state": state_payload,
        }

    def add_attachment(self, issue_id: str, url: str, title: str) -> None:
        """Attach a link to an issue; Linear treats repeated issue/url pairs idempotently."""
        data = self._graphql(
            "add attachment",
            ATTACHMENT_CREATE_MUTATION,
            {"input": {"issueId": issue_id, "title": title, "url": url}},
        )
        self._require_success("add attachment", data, "attachmentCreate")

    def close(self) -> None:
        self._client.close()

    def _state_nodes(self, connection: Mapping[str, Any]) -> list[dict[str, str]]:
        return [
            {
                "id": str(node["id"]),
                "name": str(node.get("name", "")),
                "type": str(node.get("type", "")),
            }
            for node in connection.get("nodes") or []
        ]

    def _issue_reference(self, operation: str, issue: Any) -> dict[str, str]:
        if not isinstance(issue, Mapping):
            raise self._error(f"{operation}: response did not include an issue")
        return {
            "id": str(issue.get("id", "")),
            "identifier": str(issue.get("identifier", "")),
            "url": str(issue.get("url", "")),
        }

    def _require_success(
        self,
        operation: str,
        data: Mapping[str, Any],
        field: str,
    ) -> Mapping[str, Any]:
        payload = data.get(field)
        if not isinstance(payload, Mapping) or payload.get("success") is not True:
            raise self._error(f"{operation}: operation was not successful")
        return payload

    def _graphql(
        self,
        operation: str,
        query: str,
        variables: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        response: httpx.Response | None = None
        payload: Any = None
        errors: Any = None
        for attempt in range(MAX_RETRIES + 1):
            try:
                response = self._client.post(
                    self.endpoint,
                    json={"query": query, "variables": dict(variables)},
                )
            except httpx.HTTPError:
                raise self._error(f"{operation}: network error") from None
            payload = self._json_payload(response)
            errors = payload.get("errors") if isinstance(payload, Mapping) else None
            rate_limited = response.status_code == 429 or self._is_rate_limited(errors)
            if rate_limited and attempt < MAX_RETRIES:
                self._sleep(self._retry_after(response))
                continue
            break
        assert response is not None
        if errors:
            detail = self._redact(self._error_detail(errors))
            if response.is_success:
                raise self._error(f"{operation}: {detail}")
            raise self._error(f"{operation} (HTTP {response.status_code}): {detail}")
        if not response.is_success:
            detail = self._redact(self._payload_message(payload))
            suffix = f": {detail}" if detail else ""
            raise self._error(
                f"{operation} (HTTP {response.status_code}){suffix}"
            )
        if not isinstance(payload, Mapping):
            raise self._error(f"{operation}: response was not valid JSON")
        data = payload.get("data")
        if not isinstance(data, Mapping):
            raise self._error(f"{operation}: response did not include data")
        return data

    def _json_payload(self, response: httpx.Response) -> Any:
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError:
            return {}

    def _is_rate_limited(self, errors: Any) -> bool:
        if not isinstance(errors, list):
            return False
        for error in errors:
            if not isinstance(error, Mapping):
                continue
            extensions = error.get("extensions")
            if isinstance(extensions, Mapping) and extensions.get("code") == "RATELIMITED":
                return True
        return False

    def _retry_after(self, response: httpx.Response) -> float:
        raw = response.headers.get("Retry-After")
        if raw is None:
            return DEFAULT_RETRY_AFTER
        try:
            seconds = float(raw.strip())
        except (TypeError, ValueError):
            return DEFAULT_RETRY_AFTER
        if not math.isfinite(seconds) or seconds < 0:
            return DEFAULT_RETRY_AFTER
        return min(seconds, MAX_RETRY_AFTER)

    def _error_detail(self, errors: Any) -> str:
        messages: list[str] = []
        if isinstance(errors, list):
            for error in errors:
                if isinstance(error, Mapping):
                    message = error.get("message")
                    if message is not None:
                        messages.append(str(message))
                elif error is not None:
                    messages.append(str(error))
        elif errors is not None:
            messages.append(str(errors))
        return "; ".join(messages) if messages else "unknown error"

    def _payload_message(self, payload: Any) -> str:
        if isinstance(payload, Mapping):
            message = payload.get("message")
            if message is not None:
                return str(message)
        return ""

    def _redact(self, text: str) -> str:
        for secret in self._secrets:
            if secret:
                text = text.replace(secret, "[redacted]")
        return text

    def _error(self, detail: str) -> LinearError:
        return LinearError(self._redact(f"Linear {detail}"))
