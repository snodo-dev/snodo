"""snodo.web must stay above every lower layer (Fixes #2251).

The plan detail lives in foundation, so nothing in core through recon may
import the web layer. This module checks the .importlinter contract that
encodes the boundary and independently walks the package sources with the
AST parser so a typo in the contract cannot silently weaken it.
"""

import ast
import configparser
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
IMPORTLINTER = REPO_ROOT / ".importlinter"
CONTRACT_SECTION = "importlinter:contract:web-layer"


def _module_list(raw: str) -> set[str]:
    return {line.strip() for line in raw.splitlines() if line.strip()}


def web_imports_in_source(source: str) -> list[str]:
    """Return the snodo.web imports found in a Python source string."""
    tree = ast.parse(source)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "snodo.web" or alias.name.startswith("snodo.web."):
                    found.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "snodo.web" or module.startswith("snodo.web."):
                found.append(module)
        elif isinstance(node, ast.Call):
            func = node.func
            is_import_module = (
                isinstance(func, ast.Name) and func.id == "import_module"
            ) or (isinstance(func, ast.Attribute) and func.attr == "import_module")
            if (
                is_import_module
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                name = node.args[0].value
                if name == "snodo.web" or name.startswith("snodo.web."):
                    found.append(name)
    return found


def _read_contract() -> configparser.SectionProxy:
    parser = configparser.ConfigParser()
    parser.read(IMPORTLINTER)
    assert parser.has_section(CONTRACT_SECTION), (
        f".importlinter is missing the {CONTRACT_SECTION} contract"
    )
    return parser[CONTRACT_SECTION]


def test_web_contract_forbids_snodo_web():
    contract = _read_contract()
    assert contract.get("type", "").strip() == "forbidden"
    forbidden = _module_list(contract.get("forbidden_modules", ""))
    assert forbidden == {"snodo.web"}


def test_web_contract_sources_include_lower_layers():
    contract = _read_contract()
    sources = _module_list(contract.get("source_modules", ""))
    assert "snodo.infrastructure" in sources
    assert "snodo.mcp" in sources
    assert not (sources & {"snodo.web"})


def test_no_package_source_imports_snodo_web():
    violations: list[str] = []
    files = sorted(REPO_ROOT.glob("packages/*/src/**/*.py"))
    assert files, "no package source files found under packages/*/src"
    for path in files:
        source = path.read_text(encoding="utf-8")
        for module in web_imports_in_source(source):
            violations.append(f"{path.relative_to(REPO_ROOT)}: {module}")
    assert not violations, "snodo.web imported from lower layers:\n" + "\n".join(
        violations
    )


def test_helper_flags_synthetic_web_import():
    assert web_imports_in_source("from snodo.web import x\n") == ["snodo.web"]
    assert web_imports_in_source("import snodo.web.routes_plans\n") == [
        "snodo.web.routes_plans"
    ]
    assert web_imports_in_source(
        "from importlib import import_module\nimport_module('snodo.web.app')\n"
    ) == ["snodo.web.app"]
    assert web_imports_in_source("import snodo.core\n") == []
