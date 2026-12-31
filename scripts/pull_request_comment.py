#!/usr/bin/env python3
"""Create or update the single Snodo comment on a pull request.

The script uses only the Python standard library and the GitHub REST API
address that GitHub provides in ``GITHUB_API_URL``.  A hidden HTML mark finds
an earlier comment, but only a comment written by the authenticated account is
changed; a comment by somebody else that carries the same mark is left alone.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

MARKER = "<!-- snodo-action-comment -->"
PER_PAGE = 100
TIMEOUT_SECONDS = 30
PERMISSION = "pull-requests: write"
MAX_COMMENT_CHARS = 65_536
TRUNCATION_NOTICE = (
    "\n\n_This comment was shortened because it is too long for a GitHub comment. "
    "The whole text is in the summary of the run._"
)


class CommentError(RuntimeError):
    """Raised when GitHub cannot be reached or refuses a comment request."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def _redact(text: str, token: str) -> str:
    secrets = {token}
    for name, value in os.environ.items():
        upper = name.upper()
        if value and ("KEY" in upper or "TOKEN" in upper or "SECRET" in upper):
            secrets.add(value)
    for secret in sorted((item for item in secrets if item), key=len, reverse=True):
        text = text.replace(secret, "***")
    return text


def _shorten_comment(text: str, limit: int = MAX_COMMENT_CHARS) -> str:
    """Shorten a comment at a line break and point to the run summary."""
    if len(text) <= limit:
        return text
    notice = TRUNCATION_NOTICE
    available = limit - len(notice)
    if available <= 0:
        return notice.lstrip("\n")[:limit]
    cut = text.rfind("\n", 0, available + 1)
    if cut <= 0:
        cut = available
    shortened = text[:cut].rstrip()
    if not shortened:
        shortened = text[:available].rstrip()
    return shortened + notice


def _is_permission_refusal(error: CommentError) -> bool:
    """Return whether GitHub refused access for lack of permission."""
    if error.status == 403:
        lowered = str(error).lower()
        return "rate limit" not in lowered and "abuse" not in lowered
    return False


def _headers(token: str) -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "snodo-action",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _request(
    method: str, url: str, token: str, payload: dict[str, Any] | None = None
) -> tuple[Any, Any]:
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, method=method, headers=_headers(token)
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            raw = response.read().decode("utf-8", errors="replace")
            headers = response.headers
            status = response.status
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - an unreadable error body is still an error
            detail = str(exc)
        message = _error_message(detail) or exc.reason or f"HTTP {exc.code}"
        raise CommentError(
            _redact(f"GitHub API returned HTTP {exc.code}: {message}", token),
            status=exc.code,
        ) from exc
    except urllib.error.URLError as exc:
        raise CommentError(
            _redact(f"GitHub API request failed: {exc.reason}", token)
        ) from exc
    if not raw:
        return None, headers
    try:
        return json.loads(raw), headers
    except json.JSONDecodeError as exc:
        raise CommentError(
            _redact(f"GitHub API returned invalid JSON (HTTP {status})", token),
            status=status,
        ) from exc


def _error_message(detail: str) -> str:
    try:
        data = json.loads(detail)
    except (TypeError, json.JSONDecodeError):
        return detail.strip()
    if isinstance(data, dict):
        message = data.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()
    return detail.strip()


def _next_link(headers: Any) -> str:
    link = ""
    if headers is not None:
        link = str(headers.get("Link", "") or "")
    for part in link.split(","):
        if 'rel="next"' not in part:
            continue
        start = part.find("<")
        end = part.find(">", start + 1)
        if start >= 0 and end > start:
            return part[start + 1 : end]
    return ""


def _list_comments(api_url: str, repo: str, pr: str, token: str) -> list[dict]:
    comments: list[dict] = []
    seen_ids: set[Any] = set()
    base = f"{api_url}/repos/{repo}/issues/{pr}/comments"
    url = f"{base}?per_page={PER_PAGE}&page=1"
    page = 1
    while page <= 1000 and url:
        data, headers = _request("GET", url, token)
        if not isinstance(data, list):
            raise CommentError("GitHub API returned an unexpected comment list")
        if not data:
            break
        new_items = 0
        for item in data:
            if not isinstance(item, dict):
                continue
            comments.append(item)
            item_id = item.get("id")
            if item_id is not None:
                if item_id in seen_ids:
                    continue
                seen_ids.add(item_id)
            new_items += 1
        if new_items == 0:
            break
        next_url = _next_link(headers)
        if next_url:
            url = urllib.parse.urljoin(url, next_url)
        else:
            page += 1
            url = f"{base}?per_page={PER_PAGE}&page={page}"
    return comments


def _current_login(api_url: str, token: str) -> str:
    try:
        data, _ = _request("GET", f"{api_url}/user", token)
    except CommentError:
        return ""
    if isinstance(data, dict):
        login = data.get("login")
        if isinstance(login, str) and login.strip():
            return login.strip()
    return ""


def _comment_login(comment: dict) -> str:
    user = comment.get("user")
    if not isinstance(user, dict):
        return ""
    login = user.get("login")
    return login.strip() if isinstance(login, str) else ""


def _owned_by_action(comment: dict, logins: set[str]) -> bool:
    login = _comment_login(comment)
    return bool(login) and login in logins


def post_or_update_comment(
    *,
    repo: str,
    pr: str,
    body: str,
    token: str,
    api_url: str | None = None,
    marker: str = MARKER,
) -> str:
    """Create or update the action's comment and return ``created``/``updated``."""
    api = (api_url or os.environ.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")
    if not repo:
        raise CommentError("No repository was given (GITHUB_REPOSITORY is empty).")
    if not token:
        raise CommentError("No GitHub token was given.")
    stripped = body.strip()
    text = f"{stripped}\n" if stripped.startswith(marker) else f"{marker}\n\n{stripped}\n"
    text = _shorten_comment(text)

    login = _current_login(api, token)
    logins = {login} if login else {"github-actions[bot]"}

    existing_id = None
    for comment in _list_comments(api, repo, pr, token):
        comment_body = comment.get("body")
        if not isinstance(comment_body, str) or marker not in comment_body:
            continue
        if not _owned_by_action(comment, logins):
            continue
        existing_id = comment.get("id")
        if existing_id is not None:
            break

    if existing_id is not None:
        url = f"{api}/repos/{repo}/issues/comments/{existing_id}"
        _request("PATCH", url, token, {"body": text})
        return "updated"
    url = f"{api}/repos/{repo}/issues/{pr}/comments"
    _request("POST", url, token, {"body": text})
    return "created"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pr",
        default=os.environ.get("INPUT_PR", ""),
        help="Pull request number (default: INPUT_PR)",
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY", ""),
        help="Repository owner/name (default: GITHUB_REPOSITORY)",
    )
    parser.add_argument(
        "--body-file",
        type=Path,
        default=None,
        help="File holding the comment text",
    )
    parser.add_argument(
        "--marker",
        default=MARKER,
        help="Hidden HTML mark that identifies the action's comment",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN", "") or os.environ.get(
        "INPUT_GITHUB_TOKEN", ""
    )
    pr = str(args.pr or "").strip()
    try:
        if args.body_file is None:
            raise CommentError("No --body-file was given.")
        try:
            body = args.body_file.read_text(encoding="utf-8")
        except OSError as exc:
            raise CommentError(f"Could not read the comment body: {exc}") from exc
        if not pr:
            raise CommentError("No pull request number was given.")
        outcome = post_or_update_comment(
            repo=str(args.repo or "").strip(),
            pr=pr,
            body=body,
            token=token,
            marker=args.marker,
        )
    except CommentError as exc:
        message = _redact(str(exc), token)
        if _is_permission_refusal(exc):
            print(
                f"::notice::Could not write the Snodo pull request comment ({message}). "
                f"Grant the workflow `{PERMISSION}` permission, or set the `comment` "
                "input to false."
            )
        else:
            print(
                f"::notice::Could not write the Snodo pull request comment: {message}"
            )
        print(f"snodo: {message}", file=sys.stderr)
        return 1
    print(f"snodo: {outcome} the pull request comment")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
