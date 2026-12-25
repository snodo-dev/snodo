"""The retired web plan selection modules stay deleted and unreferenced."""

import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
RETIRED = (
    'snodo.web.plan_selection',
    'snodo.web.plan_selection_log',
)


def _python_files():
    roots = [ROOT / 'snodo', ROOT / 'tests', *sorted((ROOT / 'packages').glob('*/src'))]
    for root in roots:
        for path in sorted(root.rglob('*.py')):
            if '__pycache__' not in path.parts:
                yield path


def _imported_modules(path):
    tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
    package = _package_name(path)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, path, node.lineno
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                if not package:
                    continue
                module = resolve_name('.' * node.level + (node.module or ''), package)
            else:
                module = node.module
            if module:
                yield module, path, node.lineno
                for alias in node.names:
                    if alias.name != '*':
                        yield f'{module}.{alias.name}', path, node.lineno
            elif node.level and package:
                yield package, path, node.lineno


def _package_name(path):
    relative = path.relative_to(ROOT)
    parts = list(relative.parts[:-1])
    if parts and parts[0] == 'packages' and len(parts) > 2 and parts[2] == 'src':
        parts = parts[3:]
    elif parts and parts[0] == 'tests':
        parts = []
    return '.'.join(parts)


@pytest.mark.parametrize('name', ['plan_selection.py', 'plan_selection_log.py'])
def test_web_module_is_deleted(name):
    assert not (ROOT / 'snodo' / 'web' / name).exists()


def test_no_python_file_imports_retired_modules():
    offenders = []
    for path in _python_files():
        for module, source, lineno in _imported_modules(path):
            if any(module == retired or module.startswith(retired + '.') for retired in RETIRED):
                offenders.append(f'{source.relative_to(ROOT)}:{lineno}: {module}')
    assert offenders == []
