# Outdoor weather operations

Open-air and exposed stages live or die by the weather. The
`weather` group keeps the whole loop — sources, forecasts,
observations, limits, risk assessment, holds, decisions and audience
communication — in one place, acting on real performances and real
box-office money rather than keeping a separate log nobody trusts.

## Sources, forecasts and observations

A **source** belongs to a venue: an on-site `station`, a
`forecast_service`, a `lightning_detector`, a `manual` reader or
`other`. Sources are checked like plant: a failed check puts the
source into `maintenance` and it stops feeding forecasts and
observations until a passing check restores it — there is no status
flip back to active. Retiring needs a note and is terminal. Kind
rules are enforced: a lightning detector cannot issue forecasts and
a forecast service cannot supply observations.

A **forecast snapshot** has an issued-at time and a valid window
(at most 14 days), with condition, wind and gusts, rain probability
and amount, temperature range, optional lightning distance and air
quality. A newer forecast from the same source for the same window
**supersedes** the older one; history is kept, only the current
snapshot feeds assessments, and re-issuing an older snapshot is a
stale-forecast conflict. **Observations** are point readings, one
per source per minute.

All quantities are scaled integers, never floats: wind/gusts in
tenths of a km/h (the CLI takes `32.5`), rain in tenths of a
millimetre, temperatures in tenths of a degree Celsius, lightning
in tenths of a kilometre, rain probability in basis points (the CLI
takes a percentage), money in integer USD cents.

```bash
cuelight weather source-add fc1 "Forecast feed" PARK --kind forecast_service
cuelight weather source-add wx1 "Lawn station" PARK
cuelight weather source-check WX1 2022-08-01T09:00 pass
cuelight weather forecast-record FC1 2022-08-14T08:00 \
    2022-08-14T18:00 2022-08-15T00:00 --condition storm \
    --wind 55 --gust 72.5 --rain-probability 90 --rain 8 --lightning 6
cuelight weather observation-record WX1 2022-08-14T17:00 \
    --wind 30 --gust 45 --temp 21.5
```

## Limits

**Limits** can be set per stage, per production, or per
production-on-stage; the most specific scope wins. With nothing set,
defaults come from the stage type: an outdoor stage is strict
(40 km/h wind, 60 km/h gusts, 70% rain probability, 5 mm rain,
10 km lightning radius, 5–35 °C, AQI 150, 30-minute clear period),
a thrust or in-the-round stage is looser, and indoor stages mostly
guard travel and loading. Each limit set also carries the amber
fraction (default 80% of each limit) and the lightning clear
period. Setting limits is a partial update: tighten one number
without restating the policy. Clearing a scope falls back to the
next one.

```bash
cuelight weather limits-set --venue PARK --stage LAWN \
    --max-wind 35 --lightning-radius 12
cuelight weather limits-set --production MIDSUMMER --max-gust 50
cuelight weather limits-show 1        # effective limits, with scope
cuelight weather limits-list
cuelight weather limits-clear --production MIDSUMMER
```

## Assessment

An **assessment** compares, against the effective limits, the
latest current forecast overlapping the performance window and the
latest fresh observation (within six hours) at the venue. It
answers `green`, `amber` or `red` with explicit reasons — every
breach and near-miss names its value and its limit. Amber is
reached at the amber fraction of a limit, within 2 °C of a
temperature edge, with lightning inside 1.5× the radius, or for
storm/snow/fog/heat conditions. No forecast and no fresh
observation is amber, never green: no data is not good weather. A
stale forecast (issued over 72 hours ago) or a stale observation
near curtain is amber on its own, and an active hold makes the
verdict red.

`weather check` previews without recording and exits 1 unless
green; `weather assess` stores the verdict, its reasons and a
snapshot of the limits it was judged against.

```bash
cuelight weather check 1 2022-08-14T17:00
cuelight weather assess 1 2022-08-14T17:00
cuelight weather assessment-list --performance 1
cuelight weather at-risk 2022-08-14T10:00 --within-hours 72
```

## Holds and the all-clear

Lightning observed inside a live performance's radius
**automatically opens a hold** (from two hours before curtain to
the final curtain); holds can also be started manually for wind or
rain. While a hold is active, `proceed` is refused.

A lightning **all-clear** needs evidence: the clear period must
have elapsed since the last within-radius observation at the venue
— a fresh strike restarts the clock — and a later observation must
confirm lightning beyond the radius or none detected. Other holds
clear on the recorded note.

```bash
cuelight weather hold-list --performance 1
cuelight weather hold-start 1 2022-08-14T18:00 --kind wind \
    --detail "gusts over the rig limit"
cuelight weather hold-clear 1 2022-08-14T19:15 \
    --note "cell beyond radius, clear period served"
cuelight weather holds-summary
```

## Decisions

The **decision log** records `proceed`, `delay`,
`interval_extension`, `postpone`, `cancel` and `move_indoors` with
a decider and a rationale. A decision uses the assessment you name
(refused if over 12 hours old) or assesses fresh at decision time,
supersedes the previous active decision, snapshots the refund
exposure, and raises audience-communication tasks (below).

- **Proceed** is refused while a hold is active, and lightning
  inside the radius blocks it outright — no override clears
  lightning. A red assessment can proceed only with a named
  override and a reason (`--override-by` / `--override-reason`).
- **Delay** (5–240 minutes) moves the curtain, re-checking the
  stage window against other performances, rehearsals and diary
  holds. **Interval extension** is decided during the performance.
- **Postpone** parks the performance; tickets stay valid.
- **Cancel** refunds every sold ticket in full, booking fee
  included — exactly the box-office house-cancellation rule — and
  the decision records exposure and refunded cents.
- **Move indoors** re-homes the performance on a free indoor stage
  whose sellable seats cover the house already sold.

`weather exposure` prices a cancellation before it is taken: sold
and held tickets, orders, distinct buyers, paid cents, fees and the
total exposure.

```bash
cuelight weather exposure 1
cuelight weather decide 1 delay 2022-08-14T17:00 \
    --decider "Sam Stage" --rationale "front passing" --delay-minutes 45
cuelight weather decide 1 proceed 2022-08-14T18:00 \
    --decider "Sam Stage" --rationale "set is wind-rated" \
    --override-by "Pat Producer" --override-reason "rated to 60km/h"
cuelight weather decide 1 move_indoors 2022-08-14T17:00 \
    --decider "Sam Stage" --rationale "rain" \
    --target-venue PARK --target-stage HALL
cuelight weather decide 1 cancel 2022-08-14T17:00 \
    --decider "Pat Producer" --rationale "unsafe rigging wind"
cuelight weather decisions --decision cancel
```

## Reschedule proposals

A postponed performance can be offered **proposals**: the next
genuinely free slots on the same stage — the original curtain time
on following days plus 14:00 and 19:30 alternatives — checked
against performances, rehearsals and diary holds. Generating again
supersedes open proposals. Accepting re-checks the slot, moves the
performance (back on sale if tickets were sold, otherwise
scheduled), records a `reschedule` decision and raises audience
tasks; rejecting keeps the other proposals open.

```bash
cuelight weather propose 1 2022-08-14T18:00 --search-days 14
cuelight weather proposal-list --performance 1
cuelight weather proposal-accept 2 2022-08-14T19:05 \
    --decider "Pat Producer" --rationale "evening slot works"
cuelight weather proposal-reject 1 2022-08-14T19:00 \
    --decider "Pat Producer" --note "cast unavailable at matinee"
```

## Audience communication

Every decision raises **tasks** per channel (`email`, `sms`,
`website`, `social`, `venue_signage`, `box_office_phone`, `press`)
with a due time — 15 minutes for a delay, an hour for
postpone/cancel/move, two hours for a reschedule — the buyer count
as the audience, and a ready-made message. Channels can be
overridden per decision with repeated `--channel`. Tasks are
completed or waived with a note; late completion is flagged, and
the backlog report groups what is overdue.

```bash
cuelight weather task-list --performance 1 --status pending
cuelight weather task-complete 1 2022-08-14T17:30 --note "sent to 212 buyers"
cuelight weather task-waive 6 2022-08-14T17:40 --note "no press invited"
cuelight weather backlog 2022-08-14T20:00
```

## Reports

- `weather history PERFORMANCE` — limits, exposure, assessments,
  decisions, holds, tasks and proposals for one performance.
- `weather decisions [--from --to --decision]` — the decision log.
- `weather accuracy` — forecast versus observed per source: mean
  absolute wind/gust/temperature error, a Brier-style rain score in
  basis points, and lightning hits/misses/false alarms at 10 km.
- `weather holds-summary` — hold count, automatic holds and
  durations per performance.
- `weather at-risk AT` — amber/red performances in the lookahead
  window, red first, with refund exposure.
- `weather source-health AT` — check/forecast/observation
  freshness flags per source.
