from pathlib import Path
import re


STATIC = Path(__file__).parents[2] / "snodo" / "web" / "static"


def test_plan_d3_script_is_small_and_exposes_selection() -> None:
    script = STATIC / "plan-d3.js"
    assert script.is_file()
    assert script.stat().st_size < 60_000
    source = script.read_text(encoding="utf-8")
    assert "d3-selection" in source
    assert re.search(r"\b\w+\.select\s*=", source)
    assert re.search(r"\b\w+\.selectAll\s*=", source)


def test_plan_d3_publishes_global_without_commonjs_or_amd_branches() -> None:
    source = (STATIC / "plan-d3.js").read_text(encoding="utf-8")
    assert "typeof exports" not in source
    assert "define.amd" not in source
    assert "globalThis" in source
    assert re.search(r"\.d3\s*=\s*\w+\.d3\s*\|\|\s*\{\}", source)


def test_plan_d3_license_exists() -> None:
    license_file = STATIC / "plan-d3.LICENSE.txt"
    assert license_file.is_file()
    assert "ISC" in license_file.read_text(encoding="utf-8")


def test_d3_selection_is_not_duplicated_in_other_static_files() -> None:
    for path in STATIC.iterdir():
        if path.is_file() and path.name not in {"chat.js", "plan-d3.js"}:
            assert b"d3-selection" not in path.read_bytes(), str(path)
