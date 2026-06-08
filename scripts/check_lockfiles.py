#!/usr/bin/env python3
"""Verify the hashed dev lockfiles still match requirements-dev.txt.

Each per-Python lockfile must pin every tool named in
requirements-dev.txt at exactly the version named there, with at
least one hash. CI runs this so a stale lockfile (a pin bumped in
requirements-dev.txt but not regenerated into the locks) fails
loudly instead of passing silently. Regeneration commands are in
CONTRIBUTING.md.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCKFILES = (
    "requirements-dev.lock",
    "requirements-dev-py310.lock",
    "requirements-dev-py311.lock",
)
PIN = re.compile(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?==([^\s;\\]+)")


def _pins(path: Path) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in path.read_text().splitlines():
        match = PIN.match(line.strip())
        if match:
            pins[match.group(1).lower().replace("_", "-")] = match.group(2)
    return pins


def problems(root: Path = ROOT) -> list[str]:
    """Return one message per lockfile/pin mismatch (empty = in sync)."""
    wanted = _pins(root / "requirements-dev.txt")
    found: list[str] = []
    if not wanted:
        return ["requirements-dev.txt names no pinned tools"]
    for name in LOCKFILES:
        path = root / name
        if not path.exists():
            found.append(f"{name}: missing")
            continue
        locked = _pins(path)
        text = path.read_text()
        for tool, version in sorted(wanted.items()):
            if locked.get(tool) != version:
                found.append(
                    f"{name}: {tool} locked at {locked.get(tool, 'absent')},"
                    f" requirements-dev.txt pins {version}"
                )
            elif f"{tool}==" not in text.lower() or "--hash=sha256:" not in text:
                found.append(f"{name}: {tool} has no hash")
    return found


def main() -> int:
    found = problems()
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        print("lockfiles out of sync; regenerate per CONTRIBUTING.md", file=sys.stderr)
        return 1
    print(f"lockfiles in sync: {', '.join(LOCKFILES)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
