"""Export failures must not leak to the terminal unless explicitly requested."""

import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest


class _RejectExports(BaseHTTPRequestHandler):
    def do_POST(self):
        self.send_response(501)
        self.end_headers()
        self.wfile.write(b"collector refused data")

    def log_message(self, *args):
        pass


@pytest.mark.parametrize("debug", [None, "", "1", " "])
def test_real_export_failures(debug):
    pytest.importorskip("opentelemetry.exporter.otlp.proto.http.log_exporter")
    server = HTTPServer(("127.0.0.1", 0), _RejectExports)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    env = os.environ.copy()
    env["OTEL_EXPORTER_OTLP_ENDPOINT"] = f"http://127.0.0.1:{server.server_port}"
    if debug is None:
        env.pop("SNODO_TELEMETRY_DEBUG", None)
    else:
        env["SNODO_TELEMETRY_DEBUG"] = debug
    try:
        result = subprocess.run(
            [sys.executable, "-c", '''
from snodo.infrastructure import telemetry
assert telemetry.init_telemetry("cli")
telemetry.record_counter("snodo.test", 1)
telemetry.record_log("test")
telemetry.flush_telemetry()
telemetry.shutdown_telemetry()
'''],
            env=env, capture_output=True, text=True, timeout=30, check=True,
        )
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
    assert result.stdout == ""
    if debug:
        assert "Failed to export" in result.stderr
    else:
        assert result.stderr == ""


@pytest.mark.parametrize("endpoint", [None, "", "   ", "http://localhost:4318"])
def test_disabled_does_not_change_logging_or_import_otel(endpoint):
    env = os.environ.copy()
    env.pop("SNODO_TELEMETRY_DEBUG", None)
    if endpoint is None:
        env.pop("OTEL_EXPORTER_OTLP_ENDPOINT", None)
    else:
        env["OTEL_EXPORTER_OTLP_ENDPOINT"] = endpoint
    result = subprocess.run(
        [sys.executable, "-c", '''
import builtins
import logging
import os
import sys
from snodo.infrastructure import telemetry
original_import = builtins.__import__
attempts = []
def guarded(name, *args, **kwargs):
    if name == "opentelemetry" or name.startswith("opentelemetry."):
        attempts.append(name)
        raise ImportError("extra unavailable")
    return original_import(name, *args, **kwargs)
builtins.__import__ = guarded
before = dict(logging.Logger.manager.loggerDict)
assert not telemetry.init_telemetry("cli")
assert bool(attempts) == bool(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip())
assert dict(logging.Logger.manager.loggerDict) == before
assert not any(n == "opentelemetry" or n.startswith("opentelemetry.") for n in sys.modules)
'''],
        env=env, capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == result.stderr == ""
