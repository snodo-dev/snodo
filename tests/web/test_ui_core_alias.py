"""Static checks for the orchestrator UI's @snodo/dispatch-core alias."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).parents[2]
UI = ROOT / "packages" / "snodo-orchestrator-ui"
VITE_CONFIG = UI / "vite.config.ts"
TSCONFIG = UI / "tsconfig.json"
ENTRY_RELATIVE = "../snodo-dispatch-core/src/index.ts"
ENTRY = UI / ENTRY_RELATIVE
ALIAS = "@snodo/dispatch-core"


def test_vite_config_aliases_dispatch_core_to_library_entry() -> None:
    config = VITE_CONFIG.read_text(encoding="utf-8")

    assert ALIAS in config
    assert ENTRY_RELATIVE in config


def test_tsconfig_maps_dispatch_core_and_includes_library_source() -> None:
    config = json.loads(TSCONFIG.read_text(encoding="utf-8"))
    compiler_options = config["compilerOptions"]

    assert compiler_options["paths"][ALIAS] == [ENTRY_RELATIVE]
    assert "../snodo-dispatch-core/src" in config["include"]


def test_dispatch_core_entry_file_named_by_configs_exists() -> None:
    assert ENTRY.is_file()
    assert ENTRY.resolve() == ROOT / "packages" / "snodo-dispatch-core" / "src" / "index.ts"


def test_vite_config_keeps_chat_bundle_settings() -> None:
    config = VITE_CONFIG.read_text(encoding="utf-8")

    assert 'base: "/static/"' in config
    assert "chat.js" in config
    assert "chat.css" in config
