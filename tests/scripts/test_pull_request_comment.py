from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "pull_request_comment.py"
TOKEN = "super-secret-action-token"
MARKER = "<!-- snodo-action-comment -->"


class _StandIn:
    def __init__(self) -> None:
        self.comments: list[dict] = []
        self.next_id = 1
        self.deny = False
        self.error: tuple[int, dict] | None = None
        self.requests: list[tuple[str, str]] = []


def _server(stand_in: _StandIn):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):  # keep test output quiet
            return

        def _send(self, status: int, payload: object) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            return self.headers.get("Authorization") == f"Bearer {TOKEN}"

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            if not length:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def do_GET(self):
            stand_in.requests.append(("GET", self.path))
            if not self._authorized():
                self._send(401, {"message": "Requires authentication"})
                return
            parsed = urlparse(self.path)
            if parsed.path == "/user":
                self._send(200, {"login": "snodo-bot"})
                return
            if parsed.path == "/repos/acme/repo/issues/1/comments":
                if stand_in.deny:
                    self._send(403, {"message": "Resource not accessible by integration"})
                    return
                query = parse_qs(parsed.query)
                page = int(query.get("page", ["1"])[0])
                page_size = 2
                start = (page - 1) * page_size
                page_items = stand_in.comments[start : start + page_size]
                body = json.dumps(page_items).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                if start + page_size < len(stand_in.comments):
                    base = f"http://127.0.0.1:{self.server.server_port}"
                    next_url = (
                        f"{base}/repos/acme/repo/issues/1/comments"
                        f"?per_page=100&page={page + 1}"
                    )
                    self.send_header("Link", f'<{next_url}>; rel="next"')
                self.end_headers()
                self.wfile.write(body)
                return
            self._send(404, {"message": "Not Found"})

        def do_POST(self):
            stand_in.requests.append(("POST", self.path))
            if not self._authorized():
                self._send(401, {"message": "Requires authentication"})
                return
            if stand_in.deny:
                self._send(403, {"message": "Resource not accessible by integration"})
                return
            if stand_in.error is not None:
                self._send(*stand_in.error)
                return
            parsed = urlparse(self.path)
            if parsed.path != "/repos/acme/repo/issues/1/comments":
                self._send(404, {"message": "Not Found"})
                return
            data = self._read_json()
            comment = {
                "id": stand_in.next_id,
                "body": data.get("body", ""),
                "user": {"login": "snodo-bot"},
            }
            stand_in.next_id += 1
            stand_in.comments.append(comment)
            self._send(201, comment)

        def do_PATCH(self):
            stand_in.requests.append(("PATCH", self.path))
            if not self._authorized():
                self._send(401, {"message": "Requires authentication"})
                return
            if stand_in.deny:
                self._send(403, {"message": "Resource not accessible by integration"})
                return
            parsed = urlparse(self.path)
            prefix = "/repos/acme/repo/issues/comments/"
            if not parsed.path.startswith(prefix):
                self._send(404, {"message": "Not Found"})
                return
            comment_id = int(parsed.path.removeprefix(prefix))
            data = self._read_json()
            for comment in stand_in.comments:
                if comment["id"] == comment_id:
                    comment["body"] = data.get("body", comment["body"])
                    self._send(200, comment)
                    return
            self._send(404, {"message": "Not Found"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _run(tmp_path: Path, base_url: str, body: str = "## Snodo review\n\nLooks fine.\n"):
    body_file = tmp_path / "body.md"
    body_file.write_text(body, encoding="utf-8")
    env = os.environ.copy()
    for name in (
        "INPUT_PR",
        "INPUT_GITHUB_TOKEN",
        "GITHUB_TOKEN",
        "GITHUB_REPOSITORY",
        "GITHUB_API_URL",
    ):
        env.pop(name, None)
    env.update(
        {
            "GITHUB_TOKEN": TOKEN,
            "GITHUB_REPOSITORY": "acme/repo",
            "GITHUB_API_URL": base_url,
        }
    )
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--pr",
            "1",
            "--body-file",
            str(body_file),
        ],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _with_server():
    stand_in = _StandIn()
    server, thread = _server(stand_in)
    return stand_in, server, thread


def test_first_run_creates_one_marked_comment(tmp_path):
    stand_in, server, thread = _with_server()
    try:
        result = _run(tmp_path, f"http://127.0.0.1:{server.server_port}")
    finally:
        server.shutdown()
        thread.join()
    assert result.returncode == 0, result.stderr
    assert len(stand_in.comments) == 1
    comment = stand_in.comments[0]
    assert comment["body"].startswith(MARKER)
    assert "Looks fine." in comment["body"]
    assert TOKEN not in comment["body"]


def test_later_run_changes_the_same_comment(tmp_path):
    stand_in, server, thread = _with_server()
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        first = _run(tmp_path, base_url, "first report")
        assert first.returncode == 0, first.stderr
        comment_id = stand_in.comments[0]["id"]
        second = _run(tmp_path, base_url, "second report")
    finally:
        server.shutdown()
        thread.join()
    assert second.returncode == 0, second.stderr
    assert len(stand_in.comments) == 1
    assert stand_in.comments[0]["id"] == comment_id
    assert "second report" in stand_in.comments[0]["body"]
    assert "first report" not in stand_in.comments[0]["body"]


def test_finds_own_comment_across_several_pages(tmp_path):
    stand_in, server, thread = _with_server()
    for index in range(5):
        stand_in.comments.append(
            {
                "id": stand_in.next_id,
                "body": f"unrelated comment {index}",
                "user": {"login": "someone"},
            }
        )
        stand_in.next_id += 1
    stand_in.comments.append(
        {
            "id": stand_in.next_id,
            "body": f"{MARKER}\n\nold report",
            "user": {"login": "snodo-bot"},
        }
    )
    stand_in.next_id += 1
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        result = _run(tmp_path, base_url, "new report")
    finally:
        server.shutdown()
        thread.join()
    assert result.returncode == 0, result.stderr
    assert len(stand_in.comments) == 6
    assert "new report" in stand_in.comments[-1]["body"]
    assert ("PATCH", "/repos/acme/repo/issues/comments/6") in stand_in.requests
    pages = [path for method, path in stand_in.requests if method == "GET" and "comments" in path]
    assert any("page=1" in path for path in pages)
    assert any("page=2" in path for path in pages)
    assert any("page=3" in path for path in pages)


def test_comment_of_somebody_else_with_the_mark_stays(tmp_path):
    stand_in, server, thread = _with_server()
    stand_in.comments.append(
        {
            "id": stand_in.next_id,
            "body": f"{MARKER}\n\nnot ours",
            "user": {"login": "someone-else"},
        }
    )
    stand_in.next_id += 1
    base_url = f"http://127.0.0.1:{server.server_port}"
    try:
        first = _run(tmp_path, base_url, "our report")
        second = _run(tmp_path, base_url, "our report v2")
    finally:
        server.shutdown()
        thread.join()
    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert len(stand_in.comments) == 2
    assert stand_in.comments[0]["body"] == f"{MARKER}\n\nnot ours"
    assert "our report v2" in stand_in.comments[1]["body"]


def test_no_permission_names_the_permission_in_a_notice(tmp_path):
    stand_in, server, thread = _with_server()
    stand_in.deny = True
    try:
        result = _run(tmp_path, f"http://127.0.0.1:{server.server_port}")
    finally:
        server.shutdown()
        thread.join()
    assert result.returncode == 1
    assert "pull-requests: write" in result.stdout
    assert "Resource not accessible by integration" in result.stdout
    assert "::notice::" in result.stdout
    assert TOKEN not in result.stdout + result.stderr
    assert stand_in.comments == []


def test_server_error_gives_its_reason_and_no_permission(tmp_path):
    stand_in, server, thread = _with_server()
    stand_in.error = (500, {"message": "Server exploded"})
    try:
        result = _run(tmp_path, f"http://127.0.0.1:{server.server_port}")
    finally:
        server.shutdown()
        thread.join()
    assert result.returncode == 1
    assert "::notice::" in result.stdout
    assert "Server exploded" in result.stdout
    assert "pull-requests: write" not in result.stdout
    assert "permission" not in result.stdout.lower()
    assert stand_in.comments == []


def test_long_body_is_shortened_at_a_line_and_points_to_the_summary(tmp_path):
    stand_in, server, thread = _with_server()
    lines = [f"line {index:04d} " + "x" * 80 for index in range(1000)]
    body = "## Snodo review\n\n" + "\n".join(lines) + "\n"
    try:
        result = _run(
            tmp_path, f"http://127.0.0.1:{server.server_port}", body
        )
    finally:
        server.shutdown()
        thread.join()
    assert result.returncode == 0, result.stderr
    posted = stand_in.comments[0]["body"]
    assert len(posted) <= 65_536
    assert posted.startswith(MARKER)
    assert "line 0000" in posted
    assert "line 0999" not in posted
    assert "This comment was shortened" in posted
    assert "whole text is in the summary of the run" in posted
    head = posted.split("\n\n_This comment was shortened", 1)[0]
    assert head.splitlines()[-1] in lines


def test_body_that_already_has_the_mark_keeps_a_single_marker(tmp_path):
    stand_in, server, thread = _with_server()
    try:
        result = _run(
            tmp_path,
            f"http://127.0.0.1:{server.server_port}",
            f"{MARKER}\n\npre-marked report\n",
        )
    finally:
        server.shutdown()
        thread.join()
    assert result.returncode == 0, result.stderr
    assert len(stand_in.comments) == 1
    body = stand_in.comments[0]["body"]
    assert body.startswith(MARKER)
    assert body.count(MARKER) == 1
    assert "pre-marked report" in body
