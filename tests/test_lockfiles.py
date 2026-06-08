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
