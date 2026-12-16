"""Verify the meteorjson orjson compatibility hook in fresh interpreters."""

import importlib.util
import subprocess
import sys

import pytest


def run_python(code: str) -> None:
    subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True)


def test_orjson_round_trip() -> None:
    run_python('import orjson; value = {"a": [1, 2]}; assert orjson.loads(orjson.dumps(value)) == value')


@pytest.mark.parametrize("package", ["langgraph_sdk", "langsmith"])
def test_hook_after_package_import(package: str) -> None:
    if importlib.util.find_spec(package) is None:
        pytest.skip(f"{package} is not installed in the test environment")
    run_python(
        f'import {package}; import orjson; '
        'value = {"a": [1, 2]}; assert orjson.loads(orjson.dumps(value)) == value'
    )


def test_distribution_metadata() -> None:
    run_python(
        "from importlib.metadata import PackageNotFoundError, version\n"
        "assert version('meteorjson')\n"
        "try:\n"
        "    version('orjson')\n"
        "except PackageNotFoundError:\n"
        "    pass\n"
        "else:\n"
        "    raise AssertionError('orjson distribution must not be installed')\n"
    )
