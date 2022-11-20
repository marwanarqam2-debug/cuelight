# Orchestra

The `orchestra` command group runs the pit: chairs, the players in
them, deputies, per-performance rosters with real fees, and the
hired music parts. Players are company people (see
[people.md](people.md)); rosters hang off performances (see
[boxoffice.md](boxoffice.md)).

## Chairs

A chair is an instrument and number within a production, with one
principal per section, the doubling instruments it also covers, and
the money: per-performance fee, rehearsal fee, a fee per doubling
instrument and cartage. A chair's full performance cost is fee +
doubling + cartage. Cutting a chair removes it from future rosters
without erasing its history.

```bash
cuelight --actor "Sam Stage" orchestra chair-add HAMLET flute 1 --principal \
    --doubling piccolo --fee 180 --rehearsal-fee 90 --doubling-fee 25 --cartage 10
cuelight --actor "Sam Stage" orchestra chair-add HAMLET flute 2 --fee 150
cuelight orchestra chair-list HAMLET
```

## Assignments and deputies

Assignments put a player in a chair for a date range, as the regular
or as a deputy. A chair has at most one regular at a time, and a
player cannot hold two chairs in the same production at once.
Ending an assignment early frees the chair from that date.

```bash
cuelight --actor "Sam Stage" orchestra assign HAMLET flute 1 FLUTE1 2022-09-01
cuelight --actor "Sam Stage" orchestra assign HAMLET flute 1 DEP1 2022-10-01 \
    --kind deputy --ends-on 2022-10-31
cuelight --actor "Sam Stage" orchestra assign-end 1 2022-11-30
```

## Rosters

For each performance a roster is built from the assignments covering
that date — regulars first, then deputies with a premium on the base
fee (10% unless `--deputy-premium` says otherwise). A chair with
nobody covering it, or whose player is already seated elsewhere,
comes out vacant rather than double-booked. Draft lines can be
swapped to a named deputy; confirming with vacancies takes
`--allow-vacant`; a paid roster is frozen. Fees are snapshotted on
the line, so repricing a chair never rewrites a past performance.

```bash
cuelight --actor "Sam Stage" orchestra roster-build 12
cuelight --actor "Sam Stage" orchestra roster-swap 12 cello 1 DEP1
cuelight --actor "Sam Stage" orchestra roster-status 12 confirmed
cuelight --actor "Sam Stage" orchestra roster-status 12 paid --on 2022-10-05
```

## Music parts

Part sets are the hired library: copies, a hire fee and a
replacement charge. Copies are issued to players against the copy
count, returned, or declared lost at the replacement charge. The
whole set goes back to the library only when nothing is still out;
`parts-out` flags overdue copies.

```bash
cuelight --actor "Sam Stage" orchestra part-add HAMLET FL1 "Flute 1 part" \
    --instrument flute --copies 2 --hire-fee 120 --replacement 45
cuelight --actor "Sam Stage" orchestra part-issue HAMLET FL1 FLUTE1 2022-09-05 \
    --due-on 2022-11-01
cuelight orchestra parts-out --as-of 2022-11-15
cuelight --actor "Sam Stage" orchestra part-return 1 2022-11-20
cuelight --actor "Sam Stage" orchestra part-set-return HAMLET FL1
```

## Reports

`report production` shows chairs, sections, full-pit cost per
performance, roster costs by status and parts hire/charges.
`report player` is a player's statement: performances played (and
how many as deputy), earned and paid. `report vacancies` lists
unfilled chairs on draft and confirmed rosters, soonest first.

```bash
cuelight orchestra report production HAMLET
cuelight orchestra report player FLUTE1
cuelight orchestra report vacancies
```
