"""Small credential-safe Jira REST client for Cloud and Data Center."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal
from urllib.parse import quote

import httpx
from snodo.trackers.base import TrackerError

from snodo_tracker_jira.adf import to_adf

Flavor = Literal["cloud", "datacenter"]
REQUEST_TIMEOUT = 20.0
MAX_SEARCH_PAGES = 100

# Keep REST paths centralized: Cloud currently uses the v3 API and Data Center v2.
REST_PATHS = {
    "cloud": {
        "issues": "/rest/api/3/issue",
        "search": "/rest/api/3/search/jql",
        "transitions": "/rest/api/3/issue/{key}/transitions",
        "remote_link": "/rest/api/3/issue/{key}/remotelink",
    },
    "datacenter": {
        "issues": "/rest/api/2/issue",
        "search": "/rest/api/2/search",
        "transitions": "/rest/api/2/issue/{key}/transitions",
        "remote_link": "/rest/api/2/issue/{key}/remotelink",
    },
}


class JiraError(TrackerError):
    """A Jira operation failed without retaining request credentials."""


class JiraClient:
    """Jira REST API client. Cloud credentials are ``(email, api_token)``; DC uses a PAT."""

    def __init__(
        self,
        base_url: str,
        flavor: Flavor,
        credentials: Any,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if flavor not in REST_PATHS:
            raise ValueError("flavor must be 'cloud' or 'datacenter'")
        self.base_url = base_url.rstrip("/")
        self.flavor = flavor
        self._secrets: list[str] = []
        if flavor == "cloud":
            if isinstance(credentials, Mapping):
                username = credentials.get("email", credentials.get("username", ""))
                password = credentials.get("api_token", credentials.get("token", ""))
            else:
                username, password = credentials
            auth: Any = (str(username), str(password))
            self._secrets.extend((str(username), str(password)))
            headers = None
        else:
            token = credentials.get("token", credentials.get("pat", "")) if isinstance(credentials, Mapping) else credentials
            token = str(token)
            self._secrets.append(token)
            auth = None
            headers = {"Authorization": f"Bearer {token}"}
        self._client = httpx.Client(
            base_url=self.base_url,
            auth=auth,
            headers=headers,
            transport=transport,
            timeout=httpx.Timeout(REQUEST_TIMEOUT),
        )

    def create_issue(
        self,
        project_key: str,
        issue_type_name: str,
        summary: str,
        parent_key: str | None = None,
        labels: list[str] | None = None,
        extra_fields: Mapping[str, Any] | None = None,
        description: str | None = None,
    ) -> str:
        fields: dict[str, Any] = {
            "project": {"key": project_key},
            "issuetype": {"name": issue_type_name},
            "summary": summary,
        }
        if parent_key:
            fields["parent"] = {"key": parent_key}
        if labels is not None:
            fields["labels"] = labels
        fields.update(extra_fields or {})
        if description is not None:
            fields["description"] = self.description_payload(description)
        result = self._request("create issue", "POST", self._path("issues"), json={"fields": fields})
        return str(result["key"])

    def description_payload(self, text: str) -> dict[str, Any] | str:
        """Encode plain text in the format required by this Jira flavor."""
        return to_adf(text) if self.flavor == "cloud" else text

    def update_issue(self, key: str, summary: str | None = None, description: str | None = None) -> None:
        """Update only the supplied issue text fields."""
        fields: dict[str, Any] = {}
        if summary is not None:
            fields["summary"] = summary
        if description is not None:
            fields["description"] = self.description_payload(description)
        self._request("update issue", "PUT", f"{self._path('issues')}/{quote(key, safe='')}", json={"fields": fields})

    def read_issue_content(self, key: str) -> dict[str, Any]:
        """Return Jira's unmodified summary and description fields."""
        result = self._request(
            "read issue content", "GET", f"{self._path('issues')}/{quote(key, safe='')}",
            params={"fields": "summary,description"},
        )
        fields = result["fields"]
        return {"summary": fields["summary"], "description": fields["description"]}

    def find_issues_by_label(self, project_key: str, label: str) -> list[dict[str, str]]:
        params: dict[str, str | int] = {
            "jql": f'project = "{project_key}" AND labels = "snodo" AND labels = "{label}"',
            "fields": "summary,status",
            "maxResults": 100,
        }
        issues: list[dict[str, str]] = []
        for _ in range(MAX_SEARCH_PAGES):
            result = self._request("find issues by label", "GET", self._path("search"), params=params)
            issues.extend(
                {"key": str(issue["key"]), "summary": str(issue["fields"].get("summary", "")),
                 "status": str(issue["fields"].get("status", {}).get("name", ""))}
                for issue in result.get("issues", [])
            )
            token = result.get("nextPageToken")
            if self.flavor != "cloud" or not token or result.get("isLast") is True:
                break
            params["nextPageToken"] = str(token)
        return issues

    def read_issue(self, key: str) -> dict[str, str]:
        result = self._request(
            "read issue", "GET", f"{self._path('issues')}/{quote(key, safe='')}",
            params={"fields": "status"},
        )
        return {"key": str(result["key"]), "status": str(result["fields"]["status"]["name"]),
                "url": str(result.get("self", "")).split("/rest/api/", 1)[0] + f"/browse/{quote(key, safe='')}"}

    def move_issue(self, key: str, status_name: str) -> bool:
        url = self._path("transitions", key=quote(key, safe=""))
        result = self._request("list issue transitions", "GET", url)
        transition = next((item for item in result.get("transitions", [])
                           if item.get("to", {}).get("name", "").casefold() == status_name.casefold()), None)
        if transition is None:
            return False
        self._request("move issue", "POST", url, json={"transition": {"id": transition["id"]}})
        return True

    def add_remote_link(self, key: str, url: str, title: str) -> None:
        self._request("add remote link", "POST", self._path("remote_link", key=quote(key, safe="")),
                      json={"object": {"url": url, "title": title}})

    def close(self) -> None:
        self._client.close()

    def _path(self, name: str, **values: str) -> str:
        return REST_PATHS[self.flavor][name].format(**values)

    def _request(self, operation: str, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.HTTPError:
            raise JiraError(f"Jira {operation} failed (network error)") from None
        if not response.is_success:
            try:
                payload = response.json()
                errors = payload.get("errorMessages", [])
                detail = "; ".join(str(message) for message in errors)
            except (ValueError, AttributeError):
                detail = ""
            for secret in self._secrets:
                if secret:
                    detail = detail.replace(secret, "[redacted]")
            suffix = f": {detail}" if detail else ""
            raise JiraError(f"Jira {operation} failed (HTTP {response.status_code}){suffix}")
        if response.status_code == 204 or not response.content:
            return {}
        try:
            return response.json()
        except ValueError:
            return {}
