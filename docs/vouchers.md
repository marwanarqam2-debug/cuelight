# Gift vouchers

The `voucher` command group runs gift vouchers as what they are: a
liability that sits on the books until it is spent, refunded or
expires. It complements box-office sales (see
[boxoffice.md](boxoffice.md)) and concessions (see
[concessions.md](concessions.md)); a redemption can be tied to a
box-office order and/or a performance.

## Designs

A design is what the box office sells: either a fixed denomination
(`--face 25`) or an open amount inside a band (`--min 10 --max 200`),
a validity window in days (default 365), and two policy flags —
`--no-partial` forces the whole balance to be spent in one go, and
`--no-transfer` pins the voucher to its first recipient. Retiring a
design stops new issues; vouchers already out keep working.

```bash
cuelight --actor "Sam Stage" voucher design-add GIFT25 "Gift voucher $25" --face 25
cuelight --actor "Sam Stage" voucher design-add OPEN "Open amount" \
    --min 10 --max 200 --validity-days 180
```

## Issuing

Issuing records the face value and what was actually paid, so a
promotion or a comp shows up as discount given away. Codes are
generated from the design code, a serial and a check digit
(`GIFT25-000001-8`), so a mistyped code is refused as a typo rather
than a mystery; printed stock can supply its own `--code`. Expiry is
the issue date plus the design's validity.

```bash
cuelight --actor "Sam Stage" voucher issue GIFT25 2022-09-01 \
    --recipient "Jo Guest" --recipient-email jo@example.com
cuelight --actor "Sam Stage" voucher issue OPEN 2022-09-01 --amount 75 --paid 60
cuelight --actor "Sam Stage" voucher issue GIFT25 2022-09-01 --channel comp
```

## Spending, top-ups and transfers

Redemption spends against a purpose (`tickets`, `concessions`,
`education`, `hire`, `other`), optionally naming the order and
performance it paid for. Spending more than the balance, spending
after expiry, or part-spending a `--no-partial` voucher is refused.
Reversing a redemption restores the exact balance. A top-up loads
more value onto a live voucher and pushes its expiry out by the
design's validity when that lands later. Transfers hand a live
voucher to a new recipient and are counted.

```bash
cuelight --actor "Sam Stage" voucher redeem GIFT25-000001-8 10 2022-09-10
cuelight --actor "Sam Stage" voucher reverse 1 2022-09-11 --reason "order cancelled"
cuelight --actor "Sam Stage" voucher topup GIFT25-000001-8 5 2022-09-12
cuelight --actor "Sam Stage" voucher transfer GIFT25-000001-8 "Sam Guest"
```

## Closing a voucher

Voiding is for vouchers never spent (mistakes, suspected fraud).
Refunding returns the unspent share of what was paid, pro rata to
the balance left — spend $10 of a $25 voucher bought for $20 and the
refund is $12; a comp refunds nothing. The expiry sweep closes
lapsed vouchers and recognises their unspent balance as breakage.

```bash
cuelight --actor "Sam Stage" voucher void PRINT-001 2022-09-05 --reason "printed twice"
cuelight --actor "Sam Stage" voucher refund GIFT25-000001-8 2022-09-12
cuelight --actor "Sam Stage" voucher expire-sweep 2022-09-02
```

## Reports

`report liability` shows the outstanding balance by design plus
loaded/paid/redeemed/breakage/refunded totals. `report period`
summarises a window — issued face and paid, top-ups, redemptions by
purpose, breakage, refunds and voids. `report expiring` lists live
vouchers lapsing within a window so the liability coming due is
visible before it breaks.

```bash
cuelight voucher report liability
cuelight voucher report period --since 2022-09-01 --until 2022-09-30
cuelight voucher report expiring --as-of 2027-08-15 --within-days 30
```
