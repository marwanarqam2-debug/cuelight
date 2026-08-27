"""The hashed dev lockfiles must stay in sync with the pinned tools."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def _checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_lockfiles", ROOT / "scripts" / "check_lockfiles.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_lockfiles_match_pinned_dev_tools() -> None:
    assert _checker().problems(ROOT) == []


def test_stale_lockfile_is_reported(tmp_path: Path) -> None:
    (tmp_path / "requirements-dev.txt").write_text("pytest==8.3.4\n")
    for name in _checker().LOCKFILES:
        (tmp_path / name).write_text("pytest==8.0.0 \\\n    --hash=sha256:abc\n")
    found = _checker().problems(tmp_path)
    assert len(found) == 3
    assert all("pytest" in problem for problem in found)


def test_coverage_floor_flags_neglected_file(tmp_path: Path) -> None:
    spec = importlib.util.spec_from_file_location(
        "check_coverage_floors", ROOT / "scripts" / "check_coverage_floors.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    xml = tmp_path / "coverage.xml"
    assert module.FLOOR == 0.75
    xml.write_text(
        "<coverage><packages><package><classes>"
        '<class filename="cuelight/good.py" line-rate="0.95"/>'
        '<class filename="cuelight/borderline.py" line-rate="0.76"/>'
        '<class filename="cuelight/slipping.py" line-rate="0.72"/>'
        '<class filename="cuelight/neglected.py" line-rate="0.40"/>'
        '<class filename="cuelight/__main__.py" line-rate="0.0"/>'
        "</classes></package></packages></coverage>"
    )
    found = module.problems(xml)
    assert len(found) == 2
    assert any("slipping.py" in problem and "75%" in problem for problem in found)
    assert any("neglected.py" in problem for problem in found)
