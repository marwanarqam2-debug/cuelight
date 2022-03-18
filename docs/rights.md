# Rights and royalties

A production rarely owns what it stages. Cuelight tracks who is owed
what for the play, the music, the choreography and the rest:

```bash
cuelight rights licensor-add ESTATE "The Estate" --kind estate
cuelight rights licence-add HAMLET ESTATE play 2022-09-01 2022-12-31 \
    --royalty-percent 10 --minimum 30 --advance 25 --max-performances 40
cuelight rights licence-status 1 active
cuelight rights statement 1 2022-10-01 2022-10-31
cuelight rights issue 1 2022-11-01 --due-days 30
cuelight rights pay 1 35.00 2022-11-20 --reference TRX-1
cuelight rights report HAMLET
```

## Licences

A licence ties one licensor to one production for one kind of right
(play, musical book, music, lyrics, choreography, design,
translation) over a date range. Terms: a royalty rate as a percentage
of net box-office gross, an optional per-performance minimum
guarantee, an optional advance, and an optional performance cap. At
least a rate or a minimum is required.

Licences move `draft -> active -> expired/terminated`. Two exclusive
active licences for the same production and right may not overlap in
time; non-exclusive licences and different rights may. Terminating a
licence with issued-but-unpaid statements is refused. The licence view
shows performances used against the cap, advance recouped/remaining,
and money outstanding; the production report warns when a cap is
exceeded.

## Statements

`rights statement` computes a draft statement for a period from the
performances actually performed inside both the period and the licence
term. Per performance the royalty is the greater of the rate applied
to net gross (ticket price less discounts less refunds; comps count
zero) and the minimum guarantee. Statement periods for one licence may
not overlap, so no performance is ever counted twice.

The advance recoups first: each statement absorbs royalties up to the
unrecouped advance, and only the remainder is payable. Voiding a
draft or issued-but-unpaid statement releases its recoupment and frees
its period for a corrected statement.

## Payments

Issued statements take partial payments; overpayment is refused and
the statement flips to `paid` exactly when the balance reaches zero.
