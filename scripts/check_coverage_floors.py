#!/usr/bin/env python3
"""Enforce a per-file coverage floor from a coverage.xml report.

The global gate (90% line+branch) can hide a neglected module
behind well-covered neighbours. CI runs this after pytest so
every source file must clear the floor on its own; the only
exemption is ``__main__.py``, the three-line ``python -m`` shim.
"""

from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

FLOOR = 0.70
EXEMPT = {"__main__.py"}


def problems(xml_path: Path, floor: float = FLOOR) -> list[str]:
    """Return one message per file under the floor (empty = pass)."""
    root = ET.parse(xml_path).getroot()
    found: list[str] = []
    for cls in root.iter("class"):
        filename = cls.get("filename", "")
        if Path(filename).name in EXEMPT:
            continue
        rate = float(cls.get("line-rate", "0"))
        if rate < floor:
            found.append(f"{filename}: line coverage {rate:.0%} under floor {floor:.0%}")
    return found


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else Path("coverage.xml")
    if not path.exists():
        print(f"{path} not found; run pytest with --cov-report=xml first", file=sys.stderr)
        return 2
    found = problems(path)
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        return 1
    print(f"every source file clears the {FLOOR:.0%} per-file coverage floor")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
