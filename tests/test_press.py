"""Press: allocations, invitation funnel, embargo, reviews, quotes."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

import pytest

from cuelight import press
from cuelight.db import SCHEMA_VERSION, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR
from tests.test_show import CURTAIN, add_performance, make_house

# CURTAIN is the Hamlet performance from test_show.make_house.
INVITED = "2026-09-25T10:00"
DEADLINE = "2026-09-30T17:00"
EMBARGO = "2026-10-02T00:00"


@pytest.fixture
def house(conn: sqlite3.Connection) -> sqlite3.Connection:
    make_house(conn)
    press.add_outlet(
        conn, ACTOR, code="gazette", name="The Gazette", kind="newspaper", reach_tier="national"
    )
    press.add_outlet(conn, ACTOR, code="stageblog", name="Stage Blog", kind="blog")
    press.add_contact(
        conn,
        ACTOR,
        outlet_code="GAZETTE",
        code="vera",
        name="Vera Critic",
        email="vera@gazette.example",
    )
    press.add_contact(
        conn,
        ACTOR,
        outlet_code="STAGEBLOG",
        code="ben",
        name="Ben Blogger",
        email="ben@stageblog.example",
    )
    press.add_contact(
        conn,
        ACTOR,
        outlet_code="GAZETTE",
        code="pam",
        name="Pam Photographer",
        email="pam@gazette.example",
        role="photographer",
    )
    return conn


@pytest.fixture
def press_night(house: sqlite3.Connection) -> int:
    performance_id = add_performance(house)
    press.set_allocation(
        house,
        ACTOR,
        performance_id,
        seat_cap=4,
        rsvp_deadline=DEADLINE,
        embargo_until=EMBARGO,
    )
    return performance_id


def invite(house: sqlite3.Connection, performance_id: int, contact: str, **kw: object) -> dict:
    return press.invite(
        house,
        ACTOR,
        performance_id,
        contact_code=contact,
        invited_at=INVITED,
        **kw,  # type: ignore[arg-type]
    )


def attend(house: sqlite3.Connection, performance_id: int, contact: str) -> dict:
    invitation = invite(house, performance_id, contact)
    press.respond_invitation(
        house, ACTOR, int(invitation["id"]), accepted=True, at="2026-09-26T10:00"
    )
    return press.attend_invitation(house, ACTOR, int(invitation["id"]), at=CURTAIN)


def test_outlets_and_contacts(house: sqlite3.Connection) -> None:
    outlet = press.get_outlet(house, "gazette")
    assert outlet["active_contacts"] == 2
    assert next(o["code"] for o in press.list_outlets(house)) == "GAZETTE"  # national first
    with pytest.raises(ConflictError):
        press.add_outlet(house, ACTOR, code="GAZETTE", name="Copy", kind="online")
    with pytest.raises(ValidationError):
        press.add_outlet(house, ACTOR, code="x", name="X", kind="television")
    with pytest.raises(ConflictError):  # duplicate email
        press.add_contact(
            house,
            ACTOR,
            outlet_code="STAGEBLOG",
            code="vera2",
            name="Vera Two",
            email="vera@gazette.example",
        )
    with pytest.raises(NotFoundError):
        press.get_contact(house, "nobody")
    press.set_contact_status(house, ACTOR, "PAM", status="inactive")
    assert press.get_outlet(house, "GAZETTE")["active_contacts"] == 1
    with pytest.raises(StateError):
        press.set_contact_status(house, ACTOR, "PAM", status="inactive")
    assert [c["code"] for c in press.list_contacts(house, role="photographer")] == ["PAM"]


def test_allocation_rules(house: sqlite3.Connection) -> None:
    performance_id = add_performance(house)
    with pytest.raises(NotFoundError):  # no allocation yet
        press.get_allocation(house, performance_id)
    with pytest.raises(ValidationError):  # deadline after curtain
        press.set_allocation(
            house,
            ACTOR,
            performance_id,
            seat_cap=4,
            rsvp_deadline="2026-10-03T17:00",
            embargo_until=EMBARGO,
        )
    with pytest.raises(ValidationError):  # embargo lifts before curtain
        press.set_allocation(
            house,
            ACTOR,
            performance_id,
            seat_cap=4,
            rsvp_deadline=DEADLINE,
            embargo_until="2026-10-01T00:00",
        )
    allocation = press.set_allocation(
        house, ACTOR, performance_id, seat_cap=4, rsvp_deadline=DEADLINE, embargo_until=EMBARGO
    )
    assert allocation["seats_remaining"] == 4
    invite(house, performance_id, "VERA", seats=2)
    with pytest.raises(ConflictError):  # cannot strand committed seats
        press.set_allocation(
            house, ACTOR, performance_id, seat_cap=1, rsvp_deadline=DEADLINE, embargo_until=EMBARGO
        )
    revised = press.set_allocation(
        house, ACTOR, performance_id, seat_cap=6, rsvp_deadline=DEADLINE, embargo_until=EMBARGO
    )
    assert revised["seats_committed"] == 2
    assert revised["seats_remaining"] == 4


def test_invitation_cap_and_duplicates(house: sqlite3.Connection, press_night: int) -> None:
    invite(house, press_night, "VERA", seats=2)
    with pytest.raises(ConflictError):  # one live invitation per critic
        invite(house, press_night, "VERA")
    invite(house, press_night, "BEN", seats=2)
    with pytest.raises(ConflictError):  # cap of 4 is full
        invite(house, press_night, "PAM")
    # Declining frees the seats for someone else.
    ben = press.list_invitations(house, contact_code="BEN")[0]
    press.respond_invitation(house, ACTOR, int(ben["id"]), accepted=False, at="2026-09-26T09:00")
    pam = invite(house, press_night, "PAM", seats=2)
    assert pam["status"] == "invited"
    # Ben may be re-invited after declining, once seats exist.
    press.cancel_invitation(house, ACTOR, int(pam["id"]), at="2026-09-27T09:00")
    assert invite(house, press_night, "BEN")["status"] == "invited"
    with pytest.raises(ValidationError):  # too many seats for one critic
        invite(house, press_night, "PAM", seats=5)


def test_invite_requires_allocation_and_active_press(house: sqlite3.Connection) -> None:
    performance_id = add_performance(house)
    with pytest.raises(NotFoundError):
        invite(house, performance_id, "VERA")
    press.set_allocation(
        house, ACTOR, performance_id, seat_cap=4, rsvp_deadline=DEADLINE, embargo_until=EMBARGO
    )
    press.set_outlet_status(house, ACTOR, "STAGEBLOG", status="inactive")
    with pytest.raises(StateError):
        invite(house, performance_id, "BEN")


def test_rsvp_deadline_and_chase(house: sqlite3.Connection, press_night: int) -> None:
    vera = invite(house, press_night, "VERA")
    ben = invite(house, press_night, "BEN")
    assert press.chase_list(house, now="2026-09-30T10:00") == []
    chased = press.chase_list(house, now="2026-10-01T09:00")
    assert {c["contact_code"] for c in chased} == {"VERA", "BEN"}
    with pytest.raises(StateError):  # late acceptance refused
        press.respond_invitation(
            house, ACTOR, int(vera["id"]), accepted=True, at="2026-10-01T10:00"
        )
    accepted = press.respond_invitation(
        house, ACTOR, int(vera["id"]), accepted=True, at="2026-10-01T10:00", allow_late=True
    )
    assert accepted["status"] == "accepted"
    # Declining late is always allowed.
    declined = press.respond_invitation(
        house, ACTOR, int(ben["id"]), accepted=False, at="2026-10-01T11:00"
    )
    assert declined["status"] == "declined"
    with pytest.raises(StateError):  # already answered
        press.respond_invitation(
            house, ACTOR, int(ben["id"]), accepted=True, at="2026-10-01T12:00", allow_late=True
        )


def test_attendance_window_and_no_show(house: sqlite3.Connection, press_night: int) -> None:
    vera = invite(house, press_night, "VERA")
    with pytest.raises(StateError):  # not accepted yet
        press.attend_invitation(house, ACTOR, int(vera["id"]), at=CURTAIN)
    press.respond_invitation(house, ACTOR, int(vera["id"]), accepted=True, at="2026-09-26T10:00")
    with pytest.raises(ValidationError):  # the day before is not attendance
        press.attend_invitation(house, ACTOR, int(vera["id"]), at="2026-09-30T19:30")
    with pytest.raises(ValidationError):  # no-show unknown before curtain
        press.no_show_invitation(house, ACTOR, int(vera["id"]), at="2026-10-01T12:00")
    attended = press.attend_invitation(house, ACTOR, int(vera["id"]), at=CURTAIN)
    assert attended["status"] == "attended"
    ben = invite(house, press_night, "BEN")
    press.respond_invitation(house, ACTOR, int(ben["id"]), accepted=True, at="2026-09-26T10:00")
    no_show = press.no_show_invitation(house, ACTOR, int(ben["id"]), at="2026-10-01T23:00")
    assert no_show["status"] == "no_show"
    assert press.get_contact(house, "BEN")["no_shows"] == 1


def test_review_rules_and_embargo(house: sqlite3.Connection, press_night: int) -> None:
    vera = attend(house, press_night, "VERA")
    with pytest.raises(ValidationError):  # rave must be 4.5+ stars
        press.record_review(
            house,
            ACTOR,
            int(vera["id"]),
            published_at="2026-10-02T08:00",
            verdict="rave",
            rating_half=6,
        )
    with pytest.raises(ValidationError):  # cannot publish before curtain
        press.record_review(
            house,
            ACTOR,
            int(vera["id"]),
            published_at="2026-10-01T12:00",
            verdict="positive",
            rating_half=8,
        )
    review = press.record_review(
        house,
        ACTOR,
        int(vera["id"]),
        published_at="2026-10-02T08:00",
        verdict="rave",
        rating_half=9,
        headline="A Hamlet for the ages",
    )
    assert review["stars"] == 4.5
    assert review["embargo_breached"] is False
    with pytest.raises(ConflictError):  # one review per invitation
        press.record_review(
            house, ACTOR, int(vera["id"]), published_at="2026-10-03T08:00", verdict="rave"
        )
    # Ben publishes inside the embargo: recorded, flagged as a breach.
    ben = attend(house, press_night, "BEN")
    breached = press.record_review(
        house,
        ACTOR,
        int(ben["id"]),
        published_at="2026-10-01T23:30",
        verdict="mixed",
        rating_half=5,
    )
    assert breached["embargo_breached"] is True
    assert [r["outlet_code"] for r in press.embargo_breaches(house)] == ["STAGEBLOG"]
    assert press.get_outlet(house, "STAGEBLOG")["embargo_breaches"] == 1
    # A critic who never attended cannot review.
    pam = invite(house, press_night, "PAM")
    with pytest.raises(StateError):
        press.record_review(
            house, ACTOR, int(pam["id"]), published_at="2026-10-02T08:00", verdict="positive"
        )


def test_quotes_lifecycle_and_retraction(house: sqlite3.Connection, press_night: int) -> None:
    vera = attend(house, press_night, "VERA")
    review = press.record_review(
        house,
        ACTOR,
        int(vera["id"]),
        published_at="2026-10-02T08:00",
        verdict="rave",
        rating_half=10,
    )
    quote = press.propose_quote(house, ACTOR, int(review["id"]), quote="Utterly electrifying")
    assert quote["attribution"] == "Vera Critic, The Gazette"
    with pytest.raises(ConflictError):
        press.propose_quote(house, ACTOR, int(review["id"]), quote="Utterly electrifying")
    with pytest.raises(StateError):  # must approve before use
        press.use_quote(house, ACTOR, int(quote["id"]), used_in="poster")
    approved = press.approve_quote(house, ACTOR, int(quote["id"]), at="2026-10-02T12:00")
    assert approved["approved_by"] == ACTOR
    in_use = press.use_quote(house, ACTOR, int(quote["id"]), used_in="front-of-house poster")
    assert in_use["status"] == "in_use"
    sheet = press.quote_sheet(house, "HAMLET")
    assert [q["quote"] for q in sheet] == ["Utterly electrifying"]
    # Retracting the review retires its quotes and empties the sheet.
    press.retract_review(
        house, ACTOR, int(review["id"]), at="2026-10-04T09:00", reason="wrong production"
    )
    assert press.get_quote(house, int(quote["id"]))["status"] == "retired"
    assert press.quote_sheet(house, "HAMLET") == []
    with pytest.raises(StateError):
        press.propose_quote(house, ACTOR, int(review["id"]), quote="Too late")


def test_reports(house: sqlite3.Connection, press_night: int) -> None:
    vera = attend(house, press_night, "VERA")
    press.record_review(
        house,
        ACTOR,
        int(vera["id"]),
        published_at="2026-10-02T08:00",
        verdict="rave",
        rating_half=9,
    )
    ben = invite(house, press_night, "BEN")
    press.respond_invitation(house, ACTOR, int(ben["id"]), accepted=True, at="2026-09-26T10:00")
    press.no_show_invitation(house, ACTOR, int(ben["id"]), at="2026-10-01T23:00")
    invite(house, press_night, "PAM")
    report = press.production_report(house, "HAMLET")
    assert report["invitations"] == 3
    assert report["response_rate_pct"] == 66.7
    assert report["attendance_rate_pct"] == 50.0
    assert report["no_show_rate_pct"] == 50.0
    assert report["average_stars"] == 4.5
    assert report["verdicts"] == {"rave": 1}
    outlet = press.outlet_report(house, "GAZETTE")
    assert outlet["attendance_rate_pct"] == 100.0
    assert outlet["average_stars"] == 4.5
    assert press.outlet_report(house, "STAGEBLOG")["no_shows"] == 1


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("init") == 0
    assert run("venue", "add", "GRAND", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "MAIN", "Main House") == 0
    assert run("production", "add", "HAMLET", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", CURTAIN) == 0
    capsys.readouterr()
    assert (
        run("press", "outlet-add", "gazette", "The Gazette", "newspaper", "--reach", "national")
        == 0
    )
    assert (
        run("press", "contact-add", "GAZETTE", "vera", "Vera Critic", "vera@gazette.example") == 0
    )
    assert run("press", "allocation-set", "1", "4", DEADLINE, EMBARGO) == 0
    assert run("press", "invite", "1", "VERA", INVITED, "--seats", "2") == 0
    assert run("press", "rsvp-accept", "1", "2026-09-26T10:00") == 0
    assert run("press", "attend", "1", CURTAIN) == 0
    assert (
        run(
            "press",
            "review-add",
            "1",
            "2026-10-02T08:00",
            "rave",
            "--stars",
            "4.5",
            "--headline",
            "A Hamlet for the ages",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "4.5 stars" in out
    assert run("press", "quote-add", "1", "Utterly electrifying") == 0
    assert run("press", "quote-approve", "1", "2026-10-02T12:00") == 0
    assert run("press", "quote-use", "1", "poster") == 0
    assert run("press", "quote-sheet", "HAMLET") == 0
    assert "Utterly electrifying" in capsys.readouterr().out
    assert run("press", "report", "HAMLET") == 0
    assert run("press", "outlet-report", "GAZETTE") == 0
    assert run("press", "breaches") == 0
    assert run("press", "chase", "2026-10-01T09:00") == 0
    assert run("press", "invite-list", "--production", "HAMLET") == 0
    assert run("press", "review-list", "--production", "HAMLET") == 0
    # Bad stars are unusable input (exit 2), not a crash.
    assert run("press", "review-add", "1", "2026-10-02T08:00", "rave", "--stars", "4.7") == 2


def test_schema_version(house: sqlite3.Connection) -> None:
    assert current_version(house) == SCHEMA_VERSION >= 41
