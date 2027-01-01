from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "run_validation", Path(__file__).resolve().parents[2] / "scripts/run_validation.py"
)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


@pytest.mark.parametrize(
    ("stderr", "stdout", "expected"),
    [
        (
            "Asking 3 models; the wait ends at 18:58:43 at the latest (deadline 300 s).\n"
            "model-a  started\nmodel-b  started\nmodel-c  started\n"
            "model-a  4 s  no answer\nmodel-b  4 s  no answer\nmodel-c  4 s  no answer\n"
            "Error: No model answered. The model model-a could not answer because "
            "its key was refused. Check the API key and try again.\n",
            "",
            "No model answered. The model model-a could not answer because "
            "its key was refused. Check the API key and try again.",
        ),
        ("Error: alone.", "", "alone."),
        ("progress\nError: first sentence.\nSecond line.\nCheck the key.\n", "", "first sentence.\nSecond line.\nCheck the key."),
        ("Error: old\nError: newest\nmore", "", "newest\nmore"),
        ("progress\n\nlast message\n", "", "last message"),
        ("", "progress\nError: stdout error\ncheck settings", "stdout error\ncheck settings"),
        ("", "", "`snodo review` exited with code 4"),
    ],
)
def test_review_reason(stderr, stdout, expected):
    result = subprocess.CompletedProcess(["snodo", "review"], 4, stdout, stderr)
    assert runner._review_reason(result) == expected


def test_failure_escapes_untrusted_text_and_redacts_environment_key(monkeypatch):
    monkeypatch.setenv("PROVIDER_API_KEY", "secret-provider-value")
    reason = "Error: model @person <script> [link](https://example.com)\nCheck secret-provider-value."
    result = subprocess.CompletedProcess([], 4, "", reason)
    text = runner._review_failure(runner._review_reason(result))
    assert "secret-provider-value" not in text
    assert r"\*\*\*" in text
    assert "@person" not in text
    assert "<script>" not in text
    assert "&lt;script&gt;" in text
    assert r"\[link\]\(https://example.com\)" in text
    assert "Check" in text
