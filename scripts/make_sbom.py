#!/usr/bin/env python3
"""Generate a CycloneDX JSON SBOM for Cuelight (stdlib only).

Cuelight has zero runtime dependencies; the SBOM states that
explicitly (the root component's ``dependsOn`` is empty) and lists
the only other pinned packages that touch the project -- the build
backend from ``pyproject.toml`` and the development tools from
``requirements-dev.txt`` -- as ``excluded``-scope components, since
none of them ship with or run inside the installed package.

Output is deterministic: components are sorted, keys are sorted and
no timestamp is embedded, so regenerating from the same tree yields
byte-identical JSON.

Usage: ``python scripts/make_sbom.py [--output PATH]``
(default: write to stdout).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

_PIN_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([^\s;]+)\s*$")


def _purl(name: str, version: str) -> str:
    return f"pkg:pypi/{name.lower().replace('_', '-')}@{version}"


def read_project(root: Path) -> dict[str, Any]:
    """Name, version and build-backend pin from ``pyproject.toml``.

    Parsed with anchored regexes rather than a TOML library so the
    script runs on every supported Python (3.10 has no ``tomllib``)
    with no dependencies of its own. A ``dependencies`` key appearing
    in ``[project]`` is refused loudly: the SBOM's zero-runtime-
    dependency statement must never silently go stale.
    """
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    name = re.search(r'(?m)^name\s*=\s*"([^"]+)"', text)
    version = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    backend = re.search(r'(?m)^requires\s*=\s*\[\s*"([^"]+)"\s*\]', text)
    if not (name and version and backend):
        raise ValueError("pyproject.toml: name, version or build requires not found")
    if re.search(r"(?m)^dependencies\s*=", text):
        raise ValueError(
            "pyproject.toml now declares runtime dependencies; "
            "update scripts/make_sbom.py to list them before releasing"
        )
    pin = _PIN_RE.match(backend.group(1))
    if not pin:
        raise ValueError(f"build backend is not an exact pin: {backend.group(1)!r}")
    return {
        "name": name.group(1),
        "version": version.group(1),
        "build_backend": (pin.group(1), pin.group(2)),
    }


def read_dev_requirements(root: Path) -> list[tuple[str, str]]:
    """Exact ``name==version`` pins from ``requirements-dev.txt``."""
    pins: list[tuple[str, str]] = []
    for line in (root / "requirements-dev.txt").read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        pin = _PIN_RE.match(stripped)
        if not pin:
            raise ValueError(f"requirements-dev.txt: not an exact pin: {line!r}")
        pins.append((pin.group(1), pin.group(2)))
    return pins


def _component(name: str, version: str, scope_note: str) -> dict[str, Any]:
    return {
        "type": "library",
        "bom-ref": _purl(name, version),
        "name": name,
        "version": version,
        "purl": _purl(name, version),
        # Excluded: present in the build/dev environment only, never
        # installed or imported by the shipped package.
        "scope": "excluded",
        "properties": [{"name": "cuelight:dependency-scope", "value": scope_note}],
    }


def build_sbom(root: Path = ROOT) -> dict[str, Any]:
    project = read_project(root)
    name, version = project["name"], project["version"]
    backend_name, backend_version = project["build_backend"]
    components = [_component(backend_name, backend_version, "build")]
    components += [
        _component(tool, pin, "development") for tool, pin in read_dev_requirements(root)
    ]
    components.sort(key=lambda c: (c["name"].lower(), c["version"]))
    root_ref = _purl(name, version)
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        # Deterministic serial: derived from the release identity, so
        # the same tree always produces the same document.
        "serialNumber": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, root_ref)}",
        "version": 1,
        "metadata": {
            "tools": [
                {
                    "vendor": "Cuelight",
                    "name": "scripts/make_sbom.py",
                    "version": version,
                }
            ],
            "component": {
                "type": "application",
                "bom-ref": root_ref,
                "name": name,
                "version": version,
                "purl": root_ref,
                "licenses": [{"license": {"id": "MIT"}}],
                "properties": [
                    {"name": "cuelight:runtime-dependencies", "value": "none"},
                ],
            },
        },
        "components": components,
        "dependencies": [
            # The explicit zero: the shipped package depends on
            # nothing beyond the Python standard library.
            {"ref": root_ref, "dependsOn": []},
        ],
    }


def render_sbom(root: Path = ROOT) -> str:
    return json.dumps(build_sbom(root), indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, help="write here instead of stdout")
    parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    text = render_sbom(args.root)
    if args.output:
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
