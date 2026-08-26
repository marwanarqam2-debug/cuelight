"""Shared helpers: money rows, record allowlists, invariant narrowing."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from cuelight import animals, archive, grants, insurance, records, weather
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.render import money_field_row, money_rows, money_suffix_row
from cuelight.validation import bounded_cents

# ------------------------------------------------------------- money helpers


def test_money_field_row_renders_in_place_and_keeps_none() -> None:
    row = {"code": "X", "amount_cents": 12345, "paid_cents": None, "other": 7}
    shown = money_field_row(row, "amount_cents", "paid_cents")
    assert shown == {"code": "X", "amount_cents": "$123.45", "paid_cents": None, "other": 7}
    # The source row is not mutated.
    assert row["amount_cents"] == 12345


def test_money_suffix_row_adds_suffix_free_keys() -> None:
    row = {"code": "X", "amount_cents": 500, "fee_cents": 0}
    shown = money_suffix_row(row, "amount_cents", "fee_cents")
    assert shown["amount"] == "$5.00"
    assert shown["fee"] == "$0.00"
    assert shown["amount_cents"] == 500
    assert "amount" not in row


def test_money_rows_renders_none_as_dash() -> None:
    shown = money_rows([{"total_cents": None}, {"total_cents": 250}], {"total_cents": "total"})
    assert shown[0]["total"] == "-"
    assert shown[1]["total"] == "$2.50"


def test_bounded_cents_shared_range_check() -> None:
    assert bounded_cents(100, "amount_cents", maximum=1000) == 100
    assert bounded_cents(0, "amount_cents") == 0
    with pytest.raises(ValidationError) as exc:
        bounded_cents(-1, "amount_cents", maximum=1000)
    assert exc.value.code == "out_of_range"
    with pytest.raises(ValidationError):
        bounded_cents(1001, "amount_cents", maximum=1000)
    with pytest.raises(ValidationError):
        bounded_cents(0, "amount_cents", minimum=1, maximum=1000)


# --------------------------------------------------------- invariant helper


def test_require_not_none_narrows_and_raises_typed() -> None:
    assert require_not_none("x", "thing") == "x"
    assert require_not_none(0, "count") == 0
    with pytest.raises(StateError) as exc:
        require_not_none(None, "thing")
    assert exc.value.code == "invariant_violated"
    assert exc.value.exit_code == 1


# ------------------------------------------------------------ record helpers


def test_require_identifier_allowlist() -> None:
    allowed = frozenset({"venues", "productions"})
    assert records.require_identifier("venues", allowed, "table") == "venues"
    for bad in ("venues; DROP TABLE venues", "audit_log", "VENUES", ""):
        with pytest.raises(ValidationError) as exc:
            records.require_identifier(bad, allowed, "table")
        assert exc.value.code == "bad_identifier"


def test_by_code_and_check_unique(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO venues (code, name) VALUES ('GRAND', 'Grand Theatre')")
    allowed = frozenset({"venues"})
    row = records.by_code(conn, "venues", "grand", "venue", allowed=allowed)
    assert row["name"] == "Grand Theatre"
    with pytest.raises(NotFoundError) as exc:
        records.by_code(conn, "venues", "NOPE", "venue", allowed=allowed)
    assert exc.value.code == "venue_not_found"
    with pytest.raises(ConflictError) as exc:
        records.check_unique(conn, "venues", "GRAND", "venue", allowed=allowed)
    assert exc.value.code == "venue_exists"
    records.check_unique(conn, "venues", "OTHER", "venue", allowed=allowed)
    assert records.lookup_id(conn, "venues", "GRAND", "venue", allowed=allowed) == row["id"]
    # A table outside the allowlist is refused before any SQL runs,
    # even though the table really exists.
    with pytest.raises(ValidationError) as exc:
        records.by_code(conn, "audit_log", "X", "venue", allowed=allowed)
    assert exc.value.code == "bad_identifier"
    with pytest.raises(ValidationError):
        records.check_unique(conn, "venues WHERE 1=1", "X", "venue", allowed=allowed)
    with pytest.raises(ValidationError):
        records.lookup_id(conn, "productions", "X", "venue", allowed=allowed)


def test_list_views_allowlist(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO venues (code, name) VALUES ('B', 'B Theatre')")
    conn.execute("INSERT INTO venues (code, name) VALUES ('A', 'A Theatre')")
    views = records.list_views(
        conn,
        "venues",
        [],
        [],
        "code",
        lambda venue_id: {"id": venue_id},
        allowed_from=frozenset({"venues"}),
        allowed_orders=frozenset({"code"}),
    )
    assert len(views) == 2
    filtered = records.list_views(
        conn,
        "venues",
        ["code = ?"],
        ["A"],
        "code",
        lambda venue_id: {"id": venue_id},
        allowed_from=frozenset({"venues"}),
        allowed_orders=frozenset({"code"}),
    )
    assert len(filtered) == 1
    with pytest.raises(ValidationError) as exc:
        records.list_views(
            conn,
            "venues; DROP TABLE venues",
            [],
            [],
            "code",
            lambda venue_id: {"id": venue_id},
            allowed_from=frozenset({"venues"}),
            allowed_orders=frozenset({"code"}),
        )
    assert exc.value.code == "bad_identifier"
    with pytest.raises(ValidationError):
        records.list_views(
            conn,
            "venues",
            [],
            [],
            "code; DROP TABLE venues",
            lambda venue_id: {"id": venue_id},
            allowed_from=frozenset({"venues"}),
            allowed_orders=frozenset({"code"}),
        )
    with pytest.raises(ValidationError):
        records.list_views(
            conn,
            "venues",
            [],
            [],
            "code",
            lambda venue_id: {"id": venue_id},
            allowed_from=frozenset({"venues"}),
            allowed_orders=frozenset({"code"}),
            id_column="name",
        )


def test_list_views_batch_view_called_once(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO venues (code, name) VALUES ('B', 'B Theatre')")
    conn.execute("INSERT INTO venues (code, name) VALUES ('A', 'A Theatre')")
    calls: list[list[int]] = []

    def batch(ids: list[int]) -> list[dict[str, Any]]:
        calls.append(ids)
        return [{"id": venue_id, "batched": True} for venue_id in ids]

    def view(venue_id: int) -> dict[str, Any]:
        raise AssertionError("per-row view must not run when batch_view is given")

    views = records.list_views(
        conn,
        "venues",
        [],
        [],
        "code",
        view,
        allowed_from=frozenset({"venues"}),
        allowed_orders=frozenset({"code"}),
        batch_view=batch,
    )
    assert len(calls) == 1
    assert [entry["id"] for entry in views] == calls[0]
    assert all(entry["batched"] for entry in views)
    # Empty result: still exactly one call, with no ids.
    calls.clear()
    assert (
        records.list_views(
            conn,
            "venues",
            ["code = ?"],
            ["NOPE"],
            "code",
            view,
            allowed_from=frozenset({"venues"}),
            allowed_orders=frozenset({"code"}),
            batch_view=batch,
        )
        == []
    )
    assert calls == [[]]
    # The RecordSet passthrough forwards batch_view too.
    record_set = records.RecordSet(list_from=frozenset({"venues"}), list_orders=frozenset({"code"}))
    calls.clear()
    listed = record_set.list_views(conn, "venues", [], [], "code", view, batch_view=batch)
    assert len(calls) == 1 and len(listed) == 2
    # Without batch_view the per-row path is unchanged, empty included.
    assert (
        records.list_views(
            conn,
            "venues",
            ["code = ?"],
            ["NOPE"],
            "code",
            lambda venue_id: {"id": venue_id},
            allowed_from=frozenset({"venues"}),
            allowed_orders=frozenset({"code"}),
        )
        == []
    )


def test_module_allowlists_refuse_foreign_tables(conn: sqlite3.Connection) -> None:
    """The named modules' wrappers refuse tables they do not own."""
    with pytest.raises(ValidationError) as exc:
        animals._by_code(conn, "venues", "X", "handler", "handler code")
    assert exc.value.code == "bad_identifier"
    with pytest.raises(ValidationError):
        animals._check_unique(conn, "venues", "X", "handler")
    with pytest.raises(ValidationError):
        grants._by_code(conn, "venues", "X", "funder", "funder code")
    with pytest.raises(ValidationError):
        weather._by_code(conn, "venues", "X", "source")
    with pytest.raises(ValidationError):
        archive._lookup_id(conn, "audit_log", "X", "location")
    with pytest.raises(ValidationError):
        insurance._list(conn, "venues", [], [], "code", lambda i: {"id": i})
    with pytest.raises(ValidationError):
        animals._list(
            conn, "animal_handlers", [], [], "code DESC; DROP TABLE venues", lambda i: {"id": i}
        )


def test_assignments_sql_and_column_list_allowlists() -> None:
    allowed = frozenset({"status", "decided_on"})
    assert records.assignments_sql({"status": "x"}, allowed) == "status = ?"
    assert (
        records.assignments_sql(["status", "decided_on"], allowed) == "status = ?, decided_on = ?"
    )
    assert records.column_list(["status", "decided_on"], allowed) == "status, decided_on"
    for bad in ("status; DROP TABLE venues", "audit_log", ""):
        with pytest.raises(ValidationError) as exc:
            records.assignments_sql([bad], allowed)
        assert exc.value.code == "bad_identifier"
        with pytest.raises(ValidationError):
            records.column_list([bad], allowed)


def test_licensing_close_application_refuses_bad_table(conn: sqlite3.Connection) -> None:
    """The licensing UPDATE table argument is allowlisted, not trusted."""
    from cuelight import licensing

    for bad in ("licensing_licences", "audit_log", "licensing_renewals WHERE 1=1"):
        with pytest.raises(ValidationError) as exc:
            licensing._close_application(
                conn,
                "Sam",
                bad,
                "licensing_renewal",
                1,
                status="refused",
                decided_on="2027-01-01",
                note="no",
                action="licensing.renewal_refuse",
            )
        assert exc.value.code == "bad_identifier"
