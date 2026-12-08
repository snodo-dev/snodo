#!/usr/bin/env python3
"""Summarize local ADR validator usage records for speed comparisons."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--days", type=float, default=14)
    parser.add_argument("--role", default="validator:adr")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = parser.parse_args(argv)

    from snodo.cli.commands.models_usage_stats import build_usage_stats
    from snodo.cli.commands.models_usage_stats_table import render_usage_stats

    stats = build_usage_stats(args.root, days=args.days, role=args.role)
    if args.json:
        print(json.dumps(stats, indent=2))
    else:
        print(render_usage_stats(stats))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
