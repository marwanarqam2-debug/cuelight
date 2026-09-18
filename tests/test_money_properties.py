"""Property-style tests for the money arithmetic.

No property-testing library: a fixed-seed ``random.Random`` drives
thousands of cases against exact ``Fraction``/``Decimal`` oracles, so
the run is deterministic and fast. The oracles state the rounding
rules independently of the implementations:

- ``round_half_up`` rounds half away from zero (sign-aware);
- ``apply_bp`` rounds half up toward positive infinity, i.e.
  ``floor(cents * bp / 10000 + 1/2)`` for either sign;
- ``parse_cents``/``format_cents`` are exact inverses on
  non-negative amounts, and malformed text is always refused.
"""

from __future__ import annotations

import random
from decimal import Decimal
from fractions import Fraction

import pytest

from cuelight.errors import ValidationError
from cuelight.render import money_field_row, money_rows, money_suffix_row
from cuelight.validation import (
    apply_bp,
    format_bp,
    format_cents,
    parse_cents,
    parse_percent_bp,
    round_half_up,
)

SEED = 20221226
CASES = 4000


def _rng() -> random.Random:
    return random.Random(SEED)


def _round_half_away_oracle(numerator: int, denominator: int) -> int:
    frac = Fraction(numerator, denominator)
    magnitude = abs(frac)
    rounded = (magnitude + Fraction(1, 2)).numerator // (magnitude + Fraction(1, 2)).denominator
    return rounded if frac >= 0 else -rounded


def test_round_half_up_matches_fraction_oracle() -> None:
    rng = _rng()
    for _ in range(CASES):
        numerator = rng.randint(-(10**12), 10**12)
        denominator = rng.randint(1, 10**6)
        assert round_half_up(numerator, denominator) == _round_half_away_oracle(
            numerator, denominator
        )


def test_round_half_up_exact_halves_and_sign_symmetry() -> None:
    rng = _rng()
    for _ in range(CASES):
        denominator = 2 * rng.randint(1, 10**5)
        whole = rng.randint(-(10**6), 10**6)
        numerator = whole * denominator + denominator // 2  # exact .5
        expected = whole + 1 if numerator >= 0 else whole
        assert round_half_up(numerator, denominator) == expected
        assert round_half_up(-numerator, denominator) == -round_half_up(numerator, denominator)


def test_round_half_up_error_within_half_and_monotonic() -> None:
    rng = _rng()
    for _ in range(CASES):
        denominator = rng.randint(1, 10**4)
        numerator = rng.randint(-(10**6), 10**6)
        previous = round_half_up(numerator, denominator)
        for _step in range(7):
            numerator += rng.randint(0, denominator)
            result = round_half_up(numerator, denominator)
            assert result >= previous
            assert abs(Fraction(result) - Fraction(numerator, denominator)) <= Fraction(1, 2)
            previous = result


def test_round_half_up_refuses_non_positive_denominator() -> None:
    for denominator in (0, -1, -(10**6)):
        with pytest.raises(ValidationError) as caught:
            round_half_up(100, denominator)
        assert caught.value.code == "bad_denominator"


def _apply_bp_oracle(cents: int, bp: int) -> int:
    exact = Fraction(cents * bp, 10_000) + Fraction(1, 2)
    return exact.numerator // exact.denominator  # floor


def test_apply_bp_matches_fraction_oracle() -> None:
    rng = _rng()
    for _ in range(CASES):
        cents = rng.randint(-(10**10), 10**10)
        bp = rng.randint(-20_000, 20_000)
        assert apply_bp(cents, bp) == _apply_bp_oracle(cents, bp)


def test_apply_bp_bounds_and_endpoints() -> None:
    rng = _rng()
    for _ in range(CASES):
        cents = rng.randint(0, 10**10)
        bp = rng.randint(0, 10_000)
        assert 0 <= apply_bp(cents, bp) <= cents
        assert apply_bp(cents, 0) == 0
        assert apply_bp(cents, 10_000) == cents
        assert apply_bp(0, bp) == 0


def test_apply_bp_monotonic_in_cents_and_bp() -> None:
    rng = _rng()
    for _ in range(CASES):
        bp = rng.randint(0, 20_000)
        cents = sorted(rng.randint(-(10**8), 10**8) for _ in range(6))
        results = [apply_bp(c, bp) for c in cents]
        assert results == sorted(results)
        amount = rng.randint(0, 10**8)
        rates = sorted(rng.randint(-20_000, 20_000) for _ in range(6))
        by_rate = [apply_bp(amount, r) for r in rates]
        assert by_rate == sorted(by_rate)


def test_apply_bp_nearly_additive() -> None:
    # Splitting an amount before applying a rate moves the total by
    # at most one cent of rounding.
    rng = _rng()
    for _ in range(CASES):
        a = rng.randint(0, 10**9)
        b = rng.randint(0, 10**9)
        bp = rng.randint(0, 10_000)
        assert abs(apply_bp(a + b, bp) - apply_bp(a, bp) - apply_bp(b, bp)) <= 1


def test_parse_cents_round_trips_format_cents() -> None:
    rng = _rng()
    for _ in range(CASES):
        cents = rng.randint(0, 10**12)
        assert parse_cents(format_cents(cents)) == cents
        whole, frac = divmod(cents, 100)
        assert parse_cents(f"{whole}.{frac:02d}") == cents
        assert parse_cents(f"${whole}.{frac:02d}") == cents
        assert parse_cents(f"  {whole}.{frac:02d}  ") == cents


def test_format_cents_matches_decimal_oracle() -> None:
    rng = _rng()
    for _ in range(CASES):
        cents = rng.randint(-(10**12), 10**12)
        dollars = (Decimal(cents) / 100).quantize(Decimal("0.01"))
        sign = "-" if cents < 0 else ""
        assert format_cents(cents) == f"{sign}${abs(dollars):.2f}"


def test_parse_cents_accepted_shapes() -> None:
    rng = _rng()
    for _ in range(CASES):
        whole = rng.randint(0, 10**9)
        assert parse_cents(str(whole)) == whole * 100
        tenth = rng.randint(0, 9)
        assert parse_cents(f"{whole}.{tenth}") == whole * 100 + tenth * 10


def test_parse_cents_refuses_malformed() -> None:
    rng = _rng()
    malformed = [
        "",
        " ",
        "$",
        ".5",
        "5.",
        "-1",
        "-0.01",
        "+1",
        "1,000",
        "1,000.00",
        "1.234",
        "1.2.3",
        "abc",
        "12a",
        "a12",
        "1 2",
        "$1$2",
        "1e3",
        "NaN",
        "inf",
        "0x10",
        "1_000",
        ".",
        "$.",
        "12.5.0",
    ]
    for text in malformed:
        with pytest.raises(ValidationError) as caught:
            parse_cents(text)
        assert caught.value.code == "bad_money"
    # Random corruptions of a valid amount stay refused: a letter, a
    # second dot, a comma or a third decimal place anywhere.
    for _ in range(CASES):
        whole = rng.randint(0, 10**6)
        frac = rng.randint(0, 99)
        valid = f"{whole}.{frac:02d}"
        corruption = rng.choice(
            [
                valid + rng.choice("abcdefxyz"),
                valid + ".5",
                valid + str(rng.randint(0, 9)),  # third decimal place
                f"{whole:,}.{frac:02d}" if whole >= 1000 else f"-{valid}",
                valid.replace(".", ".."),
            ]
        )
        with pytest.raises(ValidationError):
            parse_cents(corruption)


def test_percent_bp_round_trips_and_bounds() -> None:
    rng = _rng()
    for _ in range(CASES):
        bp = rng.randint(0, 10_000)
        assert parse_percent_bp(format_bp(bp)) == bp
    for text in ("100.01", "101", "1000", "-1", "7.555", "abc", ""):
        with pytest.raises(ValidationError) as caught:
            parse_percent_bp(text)
        assert caught.value.code == "bad_percent"


def test_render_money_helpers_match_format_cents() -> None:
    rng = _rng()
    for _ in range(500):
        rows = [
            {
                "fee_cents": rng.choice([None, rng.randint(-(10**8), 10**8)]),
                "total_cents": rng.randint(-(10**8), 10**8),
                "label": f"row-{i}",
            }
            for i in range(5)
        ]
        snapshot = [dict(row) for row in rows]
        rendered = money_rows(rows, {"fee_cents": "fee", "total_cents": "total"})
        suffixed = [money_suffix_row(row, "total_cents") for row in rows]
        in_place = [money_field_row(row, "fee_cents", "total_cents") for row in rows]
        for original, out, suffix, placed in zip(rows, rendered, suffixed, in_place, strict=True):
            fee = original["fee_cents"]
            assert out["fee"] == ("-" if fee is None else format_cents(int(fee)))  # type: ignore[arg-type]
            assert out["total"] == format_cents(int(original["total_cents"]))  # type: ignore[arg-type]
            assert suffix["total"] == out["total"]
            assert placed["fee_cents"] == (None if fee is None else format_cents(int(fee)))  # type: ignore[arg-type]
            assert placed["total_cents"] == out["total"]
        assert rows == snapshot  # inputs never mutated
