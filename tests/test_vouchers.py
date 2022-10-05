"""Gift vouchers: designs, issue, redemption, top-ups, breakage."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import vouchers
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import add_performance, make_house


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    vouchers.add_design(
        conn,
        ACTOR,
        code="gift25",
        name="Gift voucher $25",
        face_value_cents=2_500,
        validity_days=365,
    )
    vouchers.add_design(
        conn,
        ACTOR,
        code="open",
        name="Open amount",
        min_value_cents=1_000,
        max_value_cents=20_000,
        validity_days=180,
    )
    return conn


def issue25(conn: sqlite3.Connection, **kwargs: object) -> dict:
    return vouchers.issue(conn, ACTOR, "GIFT25", issued_on="2026-09-01", **kwargs)  # type: ignore[arg-type]


def test_design_rules(house: sqlite3.Connection) -> None:
    conn = house
    with pytest.raises(ConflictError):
        vouchers.add_design(conn, ACTOR, code="GIFT25", name="Again", face_value_cents=100)
    with pytest.raises(ValidationError):  # fixed value plus a band
        vouchers.add_design(
            conn, ACTOR, code="X1", name="X", face_value_cents=100, max_value_cents=200
        )
    with pytest.raises(ValidationError):  # open amount without a cap
        vouchers.add_design(conn, ACTOR, code="X2", name="X")
    with pytest.raises(ValidationError):  # inverted band
        vouchers.add_design(
            conn, ACTOR, code="X3", name="X", min_value_cents=500, max_value_cents=100
        )
    with pytest.raises(NotFoundError):
        vouchers.get_design(conn, "NOPE")
    design = vouchers.get_design(conn, "gift25")
    assert design["open_amount"] is False
    assert design["allow_partial"] is True
    assert vouchers.get_design(conn, "OPEN")["open_amount"] is True
    assert [d["code"] for d in vouchers.list_designs(conn)] == ["GIFT25", "OPEN"]


def test_issue_fixed_open_and_comp(house: sqlite3.Connection) -> None:
    conn = house
    voucher = issue25(conn, recipient_name="Jo", recipient_email="jo@example.com")
    assert voucher["code"].startswith("GIFT25-000001-")
    assert voucher["balance_cents"] == 2_500
    assert voucher["paid_cents"] == 2_500
    assert voucher["discount_cents"] == 0
    assert voucher["expires_on"] == "2027-09-01"
    assert voucher["status"] == "active"

    with pytest.raises(ValidationError):  # fixed design, wrong amount
        issue25(conn, amount_cents=3_000)
    with pytest.raises(ValidationError):  # open design needs an amount
        vouchers.issue(conn, ACTOR, "OPEN", issued_on="2026-09-01")
    with pytest.raises(ValidationError):  # below the band
        vouchers.issue(conn, ACTOR, "OPEN", issued_on="2026-09-01", amount_cents=500)
    with pytest.raises(ValidationError):  # above the band
        vouchers.issue(conn, ACTOR, "OPEN", issued_on="2026-09-01", amount_cents=99_999)
    with pytest.raises(ValidationError):  # paid more than face
        issue25(conn, paid_cents=3_000)
    with pytest.raises(ValidationError):  # comp takes no payment
        issue25(conn, channel="comp", paid_cents=100)

    promo = issue25(conn, paid_cents=2_000, channel="online")
    assert promo["discount_cents"] == 500
    comp = issue25(conn, channel="comp")
    assert comp["paid_cents"] == 0
    assert comp["discount_cents"] == 2_500

    printed = issue25(conn, code="PRINT-001")
    assert printed["code"] == "PRINT-001"
    with pytest.raises(ConflictError):
        issue25(conn, code="PRINT-001")

    vouchers.set_design_status(conn, ACTOR, "OPEN", "retired")
    with pytest.raises(StateError):
        vouchers.issue(conn, ACTOR, "OPEN", issued_on="2026-09-01", amount_cents=5_000)
    assert vouchers.list_designs(conn, status="retired")[0]["code"] == "OPEN"


def test_check_digit_and_lookup(house: sqlite3.Connection) -> None:
    conn = house
    voucher = issue25(conn)
    code = str(voucher["code"])
    assert vouchers.get_voucher(conn, code.lower())["id"] == voucher["id"]
    bad = code[:-1] + str((int(code[-1]) + 1) % 10)
    with pytest.raises(ValidationError):
        vouchers.get_voucher(conn, bad)
    with pytest.raises(NotFoundError):
        vouchers.get_voucher(conn, "GIFT25-000099-" + str(vouchers._check_digit(99)))


def test_redeem_partial_full_and_rules(house: sqlite3.Connection) -> None:
    conn = house
    performance_id = add_performance(conn)
    voucher = issue25(conn)
    code = str(voucher["code"])
    spent = vouchers.redeem(
        conn,
        ACTOR,
        code,
        amount_cents=1_000,
        redeemed_on="2026-09-10",
        performance_id=performance_id,
    )
    assert spent["balance_cents"] == 1_500
    assert spent["status"] == "active"
    assert spent["redeemed_cents"] == 1_000
    with pytest.raises(StateError):  # more than the balance
        vouchers.redeem(conn, ACTOR, code, amount_cents=2_000, redeemed_on="2026-09-11")
    with pytest.raises(ValidationError):  # before issue
        vouchers.redeem(conn, ACTOR, code, amount_cents=100, redeemed_on="2026-08-01")
    with pytest.raises(StateError):  # after expiry
        vouchers.redeem(conn, ACTOR, code, amount_cents=100, redeemed_on="2027-09-02")
    with pytest.raises(NotFoundError):  # unknown order
        vouchers.redeem(conn, ACTOR, code, amount_cents=100, redeemed_on="2026-09-11", order_id=999)
    done = vouchers.redeem(
        conn,
        ACTOR,
        code,
        amount_cents=1_500,
        redeemed_on="2026-09-12",
        purpose="concessions",
    )
    assert done["status"] == "redeemed"
    assert done["balance_cents"] == 0
    with pytest.raises(StateError):  # nothing left to spend
        vouchers.redeem(conn, ACTOR, code, amount_cents=100, redeemed_on="2026-09-13")
    rows = vouchers.list_redemptions(conn, code)
    assert [r["amount_cents"] for r in rows] == [1_000, 1_500]
    assert len(vouchers.list_redemptions(conn)) == 2


def test_no_partial_design(house: sqlite3.Connection) -> None:
    conn = house
    vouchers.add_design(
        conn,
        ACTOR,
        code="SINGLE",
        name="Single use",
        face_value_cents=4_000,
        allow_partial=False,
        transferable=False,
    )
    voucher = vouchers.issue(conn, ACTOR, "SINGLE", issued_on="2026-09-01")
    code = str(voucher["code"])
    with pytest.raises(StateError):
        vouchers.redeem(conn, ACTOR, code, amount_cents=1_000, redeemed_on="2026-09-02")
    with pytest.raises(StateError):  # not transferable
        vouchers.transfer(conn, ACTOR, code, recipient_name="Sam")
    spent = vouchers.redeem(conn, ACTOR, code, amount_cents=4_000, redeemed_on="2026-09-02")
    assert spent["status"] == "redeemed"


def test_reverse_redemption(house: sqlite3.Connection) -> None:
    conn = house
    voucher = issue25(conn)
    code = str(voucher["code"])
    spent = vouchers.redeem(conn, ACTOR, code, amount_cents=2_500, redeemed_on="2026-09-10")
    redemption_id = int(spent["redemption_id"])
    with pytest.raises(ValidationError):  # reversal before the spend
        vouchers.reverse_redemption(conn, ACTOR, redemption_id, reversed_on="2026-09-09")
    restored = vouchers.reverse_redemption(
        conn, ACTOR, redemption_id, reversed_on="2026-09-11", reason="order cancelled"
    )
    assert restored["balance_cents"] == 2_500
    assert restored["status"] == "active"
    assert restored["redeemed_cents"] == 0
    with pytest.raises(StateError):  # already reversed
        vouchers.reverse_redemption(conn, ACTOR, redemption_id, reversed_on="2026-09-12")
    with pytest.raises(NotFoundError):
        vouchers.reverse_redemption(conn, ACTOR, 999, reversed_on="2026-09-12")


def test_topup_extends_expiry(house: sqlite3.Connection) -> None:
    conn = house
    voucher = vouchers.issue(conn, ACTOR, "OPEN", issued_on="2026-09-01", amount_cents=5_000)
    code = str(voucher["code"])
    assert voucher["expires_on"] == "2027-02-28"
    topped = vouchers.topup(conn, ACTOR, code, amount_cents=2_000, topped_on="2026-12-01")
    assert topped["balance_cents"] == 7_000
    assert topped["loaded_cents"] == 7_000
    assert topped["paid_cents"] == 7_000
    assert topped["expires_on"] == "2027-05-30"
    with pytest.raises(ValidationError):  # overpaid top-up
        vouchers.topup(conn, ACTOR, code, amount_cents=100, topped_on="2026-12-02", paid_cents=200)
    with pytest.raises(StateError):  # expired vouchers do not top up
        vouchers.topup(conn, ACTOR, code, amount_cents=100, topped_on="2027-06-01")


def test_transfer_void_refund(house: sqlite3.Connection) -> None:
    conn = house
    voucher = issue25(conn, recipient_name="Jo")
    code = str(voucher["code"])
    moved = vouchers.transfer(
        conn, ACTOR, code, recipient_name="Sam", recipient_email="sam@example.com"
    )
    assert moved["recipient_name"] == "Sam"
    assert moved["transfers"] == 1
    assert vouchers.list_vouchers(conn, recipient_email="sam@example.com")[0]["code"] == code

    fresh = issue25(conn)
    voided = vouchers.void(
        conn, ACTOR, str(fresh["code"]), voided_on="2026-09-05", reason="printed twice"
    )
    assert voided["status"] == "void"
    assert voided["balance_cents"] == 0

    vouchers.redeem(conn, ACTOR, code, amount_cents=1_000, redeemed_on="2026-09-10")
    with pytest.raises(StateError):  # spent vouchers refund, not void
        vouchers.void(conn, ACTOR, code, voided_on="2026-09-11")
    refunded = vouchers.refund(conn, ACTOR, code, refunded_on="2026-09-12")
    # Paid 2500, spent 1000 of 2500 loaded: 1500/2500 of the money back.
    assert refunded["refund_cents"] == 1_500
    assert refunded["status"] == "refunded"
    with pytest.raises(StateError):
        vouchers.refund(conn, ACTOR, code, refunded_on="2026-09-13")

    comp = issue25(conn, channel="comp")
    comp_refund = vouchers.refund(conn, ACTOR, str(comp["code"]), refunded_on="2026-09-12")
    assert comp_refund["refund_cents"] == 0


def test_expire_sweep_and_reports(house: sqlite3.Connection) -> None:
    conn = house
    old = vouchers.issue(conn, ACTOR, "OPEN", issued_on="2026-01-01", amount_cents=5_000)
    vouchers.redeem(conn, ACTOR, str(old["code"]), amount_cents=2_000, redeemed_on="2026-02-01")
    live = issue25(conn)
    sweep = vouchers.expire_sweep(conn, ACTOR, as_of="2026-09-02")
    assert sweep["expired"] == 1
    assert sweep["breakage_cents"] == 3_000
    assert vouchers.get_voucher(conn, str(old["code"]))["status"] == "expired"
    assert vouchers.expire_sweep(conn, ACTOR, as_of="2026-09-02")["expired"] == 0

    liability = vouchers.liability_report(conn)
    assert liability["active"] == 1
    assert liability["outstanding_cents"] == 2_500
    assert liability["redeemed_cents"] == 2_000
    assert liability["breakage_cents"] == 3_000

    period = vouchers.period_report(conn, since="2026-01-01", until="2026-12-31")
    assert period["issued_count"] == 2
    assert period["issued_face_cents"] == 7_500
    assert period["redeemed_cents"] == 2_000
    assert period["redeemed_by_purpose"] == {"tickets": 2_000}
    assert period["breakage_cents"] == 3_000
    with pytest.raises(ValidationError):
        vouchers.period_report(conn, since="2026-12-31", until="2026-01-01")

    soon = vouchers.expiring_report(conn, as_of="2027-08-15", within_days=30)
    assert soon["count"] == 1
    assert soon["balance_cents"] == 2_500
    assert soon["vouchers"][0]["code"] == live["code"]
    assert vouchers.expiring_report(conn, as_of="2026-09-02", within_days=30)["count"] == 0


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("voucher", "design-add", "GIFT25", "Gift voucher", "--face", "25") == 0
    assert (
        run(
            "voucher",
            "issue",
            "GIFT25",
            "2026-09-01",
            "--recipient",
            "Jo",
            "--recipient-email",
            "jo@example.com",
        )
        == 0
    )
    out = capsys.readouterr().out
    code = next(word for word in out.split() if word.startswith("GIFT25-"))
    assert run("voucher", "redeem", code, "10", "2026-09-10") == 0
    assert "balance $15.00" in capsys.readouterr().out
    assert run("voucher", "show", code) == 0
    assert run("voucher", "list", "--status", "active") == 0
    assert run("voucher", "redemptions", code) == 0
    assert run("voucher", "topup", code, "5", "2026-09-11") == 0
    assert run("voucher", "transfer", code, "Sam") == 0
    assert run("voucher", "report", "liability") == 0
    assert "Outstanding $20.00" in capsys.readouterr().out
    assert run("voucher", "report", "period", "--since", "2026-09-01", "--until", "2026-09-30") == 0
    assert run("voucher", "report", "expiring", "--as-of", "2027-08-15") == 0
    assert run("voucher", "report", "period") == 2
    assert run("voucher", "expire-sweep", "2028-01-01") == 0
    assert "breakage $20.00" in capsys.readouterr().out
    assert run("voucher", "design-list") == 0
    assert run("voucher", "design-status", "GIFT25", "retired") == 0
    assert run("voucher", "issue", "GIFT25", "2026-09-02", actor=None) == 2
