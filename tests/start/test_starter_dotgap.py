import subprocess
import sys
from pathlib import Path

STARTER = (
    Path(__file__).resolve().parents[2]
    / "snodo"
    / "start"
    / "starters"
    / "dotgap"
)


def copy_starter(tmp_path):
    destination = tmp_path / "dotgap"
    import shutil

    shutil.copytree(STARTER, destination)
    return destination


def test_starter_tests_pass_in_a_copy(tmp_path):
    project = copy_starter(tmp_path)
    result = subprocess.run(
        [sys.executable, "-m", "unittest"],
        cwd=project,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_gap_run_exits_one_and_hides_values(tmp_path):
    project = copy_starter(tmp_path)
    env_secret = "env-secret-value-111"
    example_secret = "example-secret-value-222"
    (project / ".env").write_text(
        f"API_URL={env_secret}\n", encoding="utf-8"
    )
    (project / ".env.example").write_text(
        f"API_URL=https://example.com\nMISSING_KEY={example_secret}\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "dotgap.py"],
        cwd=project,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 1
    output = result.stdout + result.stderr
    assert "MISSING_KEY" in output
    assert env_secret not in output
    assert example_secret not in output
