"""Tests for guard package release version synchronization."""
import importlib.util
import json
import shutil
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/guard_package_release.py"
spec = importlib.util.spec_from_file_location("guard_package_release", SCRIPT)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def test_sync_updates_only_guard_package_version_in_copy(tmp_path):
    source_root = SCRIPT.parents[1]
    copied_root = tmp_path / "repo"
    (copied_root / "packages/snodo-guard").mkdir(parents=True)
    shutil.copy(source_root / "pyproject.toml", copied_root / "pyproject.toml")
    original = json.loads((source_root / "packages/snodo-guard/package.json").read_text())
    target = copied_root / "packages/snodo-guard/package.json"
    target.write_text(json.dumps(original, indent=2) + "\n")

    release.sync_version(copied_root, "9.8.7")

    updated = json.loads(target.read_text())
    assert updated["version"] == "9.8.7"
    original.pop("version")
    updated.pop("version")
    assert updated == original
