#!/usr/bin/env python3
"""Fail when a module is covered less than the quality scale asks for.

`coverage report --fail-under` only knows the total, and a total of 99 %
hides one module at 60 %. The test-coverage rule is about every module, and
config-flow-test-coverage wants all of config_flow.py.

Usage: coverage_gate.py coverage.json   (from `coverage json`)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

COMPONENT = "custom_components/onesti_lock/"
FLOOR = 95.0
FLOORS = {"config_flow.py": 100.0}


def shortfalls(report: dict) -> list[str]:
    """One line per module below its floor, or why the report proves nothing."""
    covered = {
        path.removeprefix(COMPONENT): data["summary"]["percent_covered"]
        for path, data in report["files"].items()
        if path.startswith(COMPONENT)
    }
    missing = sorted(set(FLOORS) - set(covered))
    if missing:
        return [f"{name} is not in the report, so nothing was measured" for name in missing]
    return [
        f"{name}: {percent:.2f} %, needs {FLOORS.get(name, FLOOR):g} %"
        for name, percent in sorted(covered.items())
        if percent < FLOORS.get(name, FLOOR)
    ]


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    problems = shortfalls(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    for line in problems:
        print(f"Coverage too low: {line}", file=sys.stderr)
    if not problems:
        print("Every module is at or above its coverage floor.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
