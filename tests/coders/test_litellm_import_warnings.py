"""Import-time LiteLLM registration must not emit warnings."""

import subprocess
import sys


def test_import_emits_no_litellm_warnings():
    result = subprocess.run(
        [sys.executable, "-c", "import snodo.coders.litellm"],
        capture_output=True,
        text=True,
        check=True,
    )

    assert "register_model" not in result.stdout
    assert "register_model" not in result.stderr


def test_warning_after_import_still_propagates():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import logging; import snodo.coders.litellm; "
            'logging.getLogger("LiteLLM").warning("unrelated routing warning")',
        ],
        capture_output=True,
        text=True,
        check=True,
    )

    assert "unrelated routing warning" in result.stderr
