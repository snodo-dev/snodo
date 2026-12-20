"""Allow-list for the opencode routes the dashboard chat forwards.

The opencode 2.x listener serves shell, terminal, file, credential, worktree
and configuration routes beside its chat routes. This module is the boundary
that decides whether one browser request may be forwarded: only the exact
method and path pairs below pass, parameter segments are a single safe
segment, and query keys outside the route's allow-list refuse the request.
Anything not listed is refused by default.

The check is pure. It reads its arguments only and mutates neither the caller's
query mapping nor any module state.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
from typing import Any

#: One path parameter: letters, digits, underscore and hyphen only.
_PARAMETER_RE = re.compile(r"[A-Za-z0-9_-]+")

#: Tokens in a route pattern that stand for one safe path parameter.
_PARAMETER_TOKENS = frozenset({"{sessionID}", "{requestID}", "{formID}"})

#: Path characters that never form part of a valid upstream route.
_FORBIDDEN_PATH_CHARACTERS = ("%", "\\", "\x00", "?", "#")


@dataclass(frozen=True)
class _Route:
    """One allowed method/path pair and the query keys it may carry."""

    method: str
    segments: tuple[str, ...]
    query_keys: frozenset[str] = frozenset()

    @property
    def label(self) -> str:
        return f"{self.method} /{'/'.join(self.segments)}"


_ROUTES = (
    _Route("GET", ("api", "info")),
    _Route("GET", ("api", "project")),
    _Route("GET", ("api", "model")),
    _Route(
        "GET",
        ("api", "session"),
        frozenset({"project", "limit", "order", "cursor", "archived", "parentID", "search"}),
    ),
    _Route("POST", ("api", "session")),
    _Route("GET", ("api", "session", "{sessionID}")),
    _Route("PATCH", ("api", "session", "{sessionID}")),
    _Route(
        "GET",
        ("api", "session", "{sessionID}", "message"),
        frozenset({"limit", "order", "cursor", "type"}),
    ),
    _Route("POST", ("api", "session", "{sessionID}", "prompt")),
    _Route("POST", ("api", "session", "{sessionID}", "model")),
    _Route(
        "POST",
        ("api", "session", "{sessionID}", "interrupt"),
        frozenset({"resume"}),
    ),
    _Route("GET", ("api", "session", "{sessionID}", "permission")),
    _Route(
        "POST",
        ("api", "session", "{sessionID}", "permission", "{requestID}", "reply"),
    ),
    _Route("GET", ("api", "session", "{sessionID}", "form")),
    _Route("POST", ("api", "session", "{sessionID}", "form", "{formID}", "reply")),
    _Route("GET", ("api", "event"), frozenset({"types"})),
)


@dataclass(frozen=True)
class AllowlistDecision:
    """The verdict for one method, path and query mapping.

    ``matched_route`` names the allow-listed route when the method and path
    match, even if a query key causes refusal. ``refused_query_keys`` lists the
    sorted keys outside that route's query allow-list; it is the mapping to
    tell the caller which keys were dropped or refused.
    """

    allowed: bool
    matched_route: str | None = None
    refused_query_keys: tuple[str, ...] = ()

    @property
    def dropped_query_keys(self) -> tuple[str, ...]:
        """Alias of ``refused_query_keys`` for callers that filter queries."""
        return self.refused_query_keys


def _split_path(path: str) -> tuple[str, ...] | None:
    """Return the decoded path segments, or ``None`` for an unsafe path."""
    if not path.startswith("/api/"):
        return None
    if any(character in path for character in _FORBIDDEN_PATH_CHARACTERS):
        return None
    if any(ord(character) < 0x20 or ord(character) == 0x7F for character in path):
        return None
    return tuple(path[1:].split("/"))


def _matches(route: _Route, segments: tuple[str, ...]) -> bool:
    if len(route.segments) != len(segments):
        return False
    for expected, actual in zip(route.segments, segments):
        if expected in _PARAMETER_TOKENS:
            if _PARAMETER_RE.fullmatch(actual) is None:
                return False
        elif actual != expected:
            return False
    return True


def _match_route(method: Any, path: Any) -> _Route | None:
    if not isinstance(method, str) or not isinstance(path, str):
        return None
    segments = _split_path(path)
    if segments is None:
        return None
    for route in _ROUTES:
        if route.method == method and _matches(route, segments):
            return route
    return None


def _query_keys(query: Any) -> tuple[Any, ...] | None:
    """Return the query mapping's keys, or ``None`` when it is not a mapping."""
    if query is None:
        return ()
    if not isinstance(query, Mapping):
        return None
    return tuple(query.keys())


def _refused_names(keys: tuple[Any, ...], allowed: frozenset[str]) -> tuple[str, ...]:
    refused: set[str] = set()
    for key in keys:
        if not isinstance(key, str):
            refused.add(repr(key))
        elif key not in allowed:
            refused.add(key)
    return tuple(sorted(refused))


def check_request(
    method: str,
    path: str,
    query: Mapping[str, Any] | None = None,
) -> AllowlistDecision:
    """Return the full allow-list verdict for one upstream request."""
    route = _match_route(method, path)
    keys = _query_keys(query)
    if keys is None:
        return AllowlistDecision(allowed=False, matched_route=route.label if route else None)
    if route is None:
        return AllowlistDecision(
            allowed=False,
            matched_route=None,
            refused_query_keys=_refused_names(keys, frozenset()),
        )
    refused = _refused_names(keys, route.query_keys)
    return AllowlistDecision(
        allowed=not refused,
        matched_route=route.label,
        refused_query_keys=refused,
    )


def is_allowed(
    method: str,
    path: str,
    query: Mapping[str, Any] | None = None,
) -> bool:
    """Return whether the method, upstream path and query may be forwarded."""
    return check_request(method, path, query).allowed


def allowed_query_keys(method: str, path: str) -> frozenset[str] | None:
    """Return the query keys allowed on a method and path, or ``None``."""
    route = _match_route(method, path)
    return route.query_keys if route is not None else None
