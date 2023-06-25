# Stage diary

A stage diary is where a venue's future is negotiated. A hold
reserves stage time for a production — fit-up, tech, dress, a
performance or rehearsal block, a hire — or for the house itself
(maintenance, a dark day). Holds walk `pencilled -> held ->
confirmed`, or out through `released`, `cancelled` and `expired`.

```bash
cuelight diary hold-add GRAND MAIN tech 2022-09-14T09:00 2022-09-18T18:00 \
    --production HAMLET --status held --expires 2022-08-01T09:00
cuelight diary hold-add GRAND MAIN fit_up 2022-09-14T09:00 2022-09-18T18:00 \
    --production CABARET --rank 2
cuelight diary contention --venue GRAND
cuelight diary hold-confirm 1
cuelight diary hold-add GRAND MAIN dark 2022-12-25T00:00 2022-12-26T00:00 \
    --status confirmed
cuelight diary timeline GRAND MAIN 2022-09-14T00:00 2022-09-19T00:00
cuelight diary utilisation GRAND MAIN 2022-09-14T00:00 2022-09-21T00:00
cuelight diary sweep-expired 2022-08-02T09:00
```

## Options versus promises

Pencilled and held entries are options: they may overlap each other,
and `contention` reports who is competing for the same stage time,
ranked by option rank. A confirmed hold is a promise. Confirming
refuses if the hold overlaps another confirmed hold, a live
performance, or a stage rehearsal belonging to a different
production — the holding production's own performances and
rehearsals are the point of the hold, not a clash, and one
production may hold overlapping blocks of its own.

The promise binds in both directions: scheduling a performance or a
stage rehearsal inside another production's confirmed hold is
refused, and dark or maintenance blackouts block every production.
House holds carry no production; production holds require one, and
the schema enforces both.

## Expiry and first refusal

Options carry an expiry; `sweep-expired` releases lapsed pencils and
holds so the diary does not fill with ghosts. Releasing (or
cancelling) a confirmed hold names the waiting options that now
have first refusal on the freed time, in rank order, so the next
company can be called before the dates are offered elsewhere.

## Reports

`timeline` merges holds, performances and rehearsals into one diary
per stage. `utilisation` summarises confirmed hours by kind against
the period, with the performance count, so a dark week is visible
before it becomes a lost week.
