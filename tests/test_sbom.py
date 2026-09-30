"""The CycloneDX SBOM: structure, contents and determinism."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_make_sbom() -> ModuleType:
    spec = importlib.util.spec_from_file_location("make_sbom", ROOT / "scripts" / "make_sbom.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_sbom = _load_make_sbom()


def _dev_pins() -> set[tuple[str, str]]:
    pins = set()
    for line in (ROOT / "requirements-dev.txt").read_text(encoding="utf-8").splitlines():
        match = re.match(r"^([A-Za-z0-9._-]+)==([^\s]+)$", line.strip())
        if match:
            pins.add((match.group(1), match.group(2)))
    return pins


def test_sbom_structure_and_zero_runtime_dependencies() -> None:
    sbom = make_sbom.build_sbom(ROOT)
    assert sbom["bomFormat"] == "CycloneDX"
    assert sbom["specVersion"] == "1.5"
    assert sbom["serialNumber"].startswith("urn:uuid:")
    root = sbom["metadata"]["component"]
    assert root["name"] == "cuelight"
    assert root["type"] == "application"
    assert {"name": "cuelight:runtime-dependencies", "value": "none"} in root["properties"]
    # The shipped package depends on nothing: explicit empty list,
    # and every listed component is excluded from the deliverable.
    assert sbom["dependencies"] == [{"ref": root["bom-ref"], "dependsOn": []}]
    assert sbom["components"], "build/dev components are still listed"
    assert all(c["scope"] == "excluded" for c in sbom["components"])


def test_sbom_components_match_pins() -> None:
    sbom = make_sbom.build_sbom(ROOT)
    by_scope: dict[str, set[tuple[str, str]]] = {}
    for component in sbom["components"]:
        note = component["properties"][0]["value"]
        by_scope.setdefault(note, set()).add((component["name"], component["version"]))
        assert component["purl"] == (f"pkg:pypi/{component['name'].lower()}@{component['version']}")
    assert by_scope["development"] == _dev_pins()
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    backend = re.search(r'requires\s*=\s*\["([A-Za-z0-9._-]+)==([^"]+)"\]', pyproject)
    assert backend is not None
    assert by_scope["build"] == {(backend.group(1), backend.group(2))}
    # Root version is the package version, not a stale copy.
    version = re.search(r'(?m)^version\s*=\s*"([^"]+)"', pyproject)
    assert version is not None
    assert sbom["metadata"]["component"]["version"] == version.group(1)


def test_sbom_output_is_deterministic(tmp_path: Path) -> None:
    first = make_sbom.render_sbom(ROOT)
    assert first == make_sbom.render_sbom(ROOT)
    assert json.loads(first) == make_sbom.build_sbom(ROOT)
    output = tmp_path / "sbom.cdx.json"
    assert make_sbom.main(["--output", str(output), "--root", str(ROOT)]) == 0
    assert output.read_text(encoding="utf-8") == first


def test_sbom_refuses_undeclared_runtime_dependencies(tmp_path: Path) -> None:
    # If a runtime dependency is ever added, generation must fail
    # loudly rather than keep claiming there are none.
    (tmp_path / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["setuptools==84.2.1"]\n\n'
        '[project]\nname = "cuelight"\nversion = "9.9.9"\n'
        'dependencies = ["requests"]\n',
        encoding="utf-8",
    )
    (tmp_path / "requirements-dev.txt").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="runtime dependencies"):
        make_sbom.build_sbom(tmp_path)
