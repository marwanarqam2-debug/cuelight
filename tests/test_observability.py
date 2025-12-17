"""Structured logging, the health command and the Docker image."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from cuelight.db import SCHEMA_VERSION
from cuelight.observability import health

ROOT = Path(__file__).resolve().parent.parent


def test_health_reports_a_sound_database(conn: sqlite3.Connection) -> None:
    data = health(conn)
    assert data["ok"] is True
    assert data["schema_version"] == SCHEMA_VERSION
    assert data["expected_schema_version"] == SCHEMA_VERSION
    assert data["integrity_check"] == ["ok"]
    assert data["foreign_key_violations"] == 0
    assert data["tables"] > 50
    assert data["database_bytes"] > 0


def test_doctor_command_text_and_json(run, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("doctor") == 0
    out = capsys.readouterr().out
    assert "doctor ok" in out
    assert run("--json", "doctor") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True


def test_verbose_emits_one_json_log_line(run, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("--verbose", "doctor") == 0
    captured = capsys.readouterr()
    lines = [line for line in captured.err.splitlines() if line.strip()]
    assert len(lines) == 1
    event = json.loads(lines[0])
    assert event["event"] == "cli.invocation"
    assert event["command"] == "doctor"
    assert event["exit_code"] == 0
    assert event["actor"] == "Sam Stage"
    assert event["duration_ms"] >= 0
    assert "error_code" not in event


def test_verbose_logs_the_error_code(run, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("--verbose", "venue", "show", "NOPE") == 1
    captured = capsys.readouterr()
    events = [json.loads(line) for line in captured.err.splitlines() if line.startswith("{")]
    assert len(events) == 1
    assert events[0]["exit_code"] == 1
    assert events[0]["error_code"] == "venue_not_found"


def test_quiet_by_default(run, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("doctor") == 0
    assert capsys.readouterr().err == ""


def test_dockerfile_runs_the_cli_as_non_root() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert 'ENTRYPOINT ["cuelight"]' in dockerfile
    assert "USER cuelight" in dockerfile
    assert "CUELIGHT_DB=/data/cuelight.db" in dockerfile
    assert (ROOT / ".dockerignore").exists()
