"""End-to-end CLI behaviour: exit codes, JSON, actor requirement."""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest


def test_happy_path(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("init") == 0
    assert run("venue", "add", "grand", "Grand Theatre", "--city", "Cairo") == 0
    assert run("stage", "add", "GRAND", "main", "Main House", "--licensed-capacity", "100") == 0
    assert run("section", "add", "GRAND", "MAIN", "stalls", "Stalls") == 0
    assert (
        run(
            "seat",
            "add-row",
            "GRAND",
            "MAIN",
            "STALLS",
            "A",
            "10",
            "--accessible",
            "1",
            "--companion",
            "2",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "Added 10 seats" in out
    assert run("venue", "list") == 0
    assert run("stage", "list", "GRAND") == 0
    assert run("section", "list", "GRAND", "MAIN") == 0
    assert run("seat", "list", "GRAND", "MAIN", "STALLS") == 0
    assert run("venue", "show", "GRAND") == 0
    assert run("audit") == 0


def test_json_output(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str], tmp_path: object
) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    capsys.readouterr()
    # --json is a global flag; exercise it through a direct main() call.
    from pathlib import Path

    from cuelight.cli import main

    db = Path(str(tmp_path)) / "cli.db"
    assert main(["--db", str(db), "--json", "venue", "list"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["code"] == "GRAND"


def test_mutation_requires_actor(run: Callable[..., int]) -> None:
    assert run("venue", "add", "grand", "Grand", actor=None) == 2


def test_negative_answer_exit_1(run: Callable[..., int]) -> None:
    assert run("venue", "show", "NOPE") == 1


def test_bad_input_exit_2(run: Callable[..., int]) -> None:
    assert run("venue", "add", "bad code!", "Nope") == 2
    assert run("seat", "add-row", "X", "Y", "Z", "A", "3", "--accessible", "one") == 2


def test_no_command_exit_2(run: Callable[..., int]) -> None:
    assert run() == 2


def test_repeated_main_calls_do_not_leak_defaults(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str], tmp_path: object
) -> None:
    """The cached parser must not carry flags between invocations."""
    from pathlib import Path

    from cuelight.cli import main

    db = Path(str(tmp_path)) / "cli.db"
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    capsys.readouterr()
    assert main(["--db", str(db), "--json", "venue", "list"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["code"] == "GRAND"
    # Without --json the next call renders text again, and an actor
    # supplied once is not remembered for a later mutation.
    assert main(["--db", str(db), "venue", "list"]) == 0
    assert "GRAND" in capsys.readouterr().out
    assert main(["--db", str(db), "--actor", "Sam Stage", "venue", "add", "royal", "Royal"]) == 0
    capsys.readouterr()
    assert main(["--db", str(db), "venue", "add", "lyric", "Lyric"]) == 2
