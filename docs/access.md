# Accessibility services

A **provision** is one access service attached to one performance:
`captioned`, `audio_described`, `sign_language`, `relaxed`,
`touch_tour`, `large_print` or `hearing_loop`. A performance carries
at most one live provision of each kind, and a provision walks
`planned -> confirmed -> delivered`, or `cancelled` — which cancels
its open requests and releases its equipment back to the pool.

```bash
cuelight access provision-add 12 captioned 20 --provider CaptionCo \
    --booking-deadline 2022-09-28T17:00
cuelight access provision-add 12 touch_tour 12 --start-offset-minutes 75
cuelight access request-add 1 "Nadia" --seats 2 --email nadia@example.com
cuelight access request-approve 1
cuelight access pool-set GRAND headset 24
cuelight access allocate 1 headset 18
cuelight access coverage HAMLET
cuelight access unmet
cuelight access upcoming 2022-09-25T00:00 --within-days 14
```

## Provision rules

Captioning and audio description need a named provider or an
equipment note — somebody or something has to deliver the service. A
touch tour must start before curtain (`--start-offset-minutes`), and
a booking deadline must fall before curtain. Provisions cannot be
planned for cancelled, postponed or already-performed performances.
Cancelling a provision frees its kind, so a replacement can be
planned for the same performance.

## Requests and the waitlist

Patron **requests** ask for seats against the provision's capacity
(party size is recorded separately for the front-of-house team).
Approval is capacity-checked: a request that fits is approved, one
that does not is **waitlisted** rather than refused. When an approved
request cancels, the waitlist is promoted first-come-first-served,
skipping parties too large for the seats that freed up, until no
waiting party fits. Requests arriving after the booking deadline are
refused. Declining a request requires a reason, so unmet demand is
explainable; fulfilling requires the provision to be confirmed first.

## Equipment pools

Pools of headsets, receivers, caption units and hearing-loop units
belong to a venue. Allocating units to a provision counts every
allocation whose performance window overlaps (runtime plus intervals)
against the pool total, so two simultaneous shows cannot promise the
same headsets — while back-to-back performances can reuse them. A
pool cannot shrink below its peak committed allocation.

## Reports

`access coverage PRODUCTION` shows which performances carry which
kinds, with counts and percentages per kind. `access unmet` lists
waitlisted and declined demand by kind. `access upcoming AS_OF` lists
planned provisions with a curtain inside the window that still await
confirmation.

## Providers and bookings

**Providers** are the captioners, describers and interpreters behind
the provisions. Each covers named kinds, needs prep time before the
service and turnaround after the show, and accepts bookings only
with a minimum lead time before curtain:

```bash
cuelight --actor "Sam Stage" access provider-add CAPTIONCO CaptionCo \
  bookings@captionco.example captioned --prep-minutes 90 --min-lead-days 7
cuelight --actor "Sam Stage" access book 1 CAPTIONCO 300.00 \
  --booked-at 2022-09-01T10:00
cuelight --actor "Sam Stage" access provision-status 1 confirmed
cuelight --actor "Sam Stage" access booking-status 1 confirmed
cuelight --actor "Sam Stage" access provision-status 1 delivered
cuelight --actor "Sam Stage" access booking-status 1 delivered
cuelight --actor "Sam Stage" access booking-invoice 1 \
  --on 2022-10-02 --reference INV-1
cuelight --actor "Sam Stage" access booking-pay 1 300.00 --paid-on 2022-10-03
```

A booking (`requested -> confirmed -> delivered`, or `cancelled`)
holds the provider from prep before the service until turnaround
after the show; that window may not overlap their other live
bookings, so nobody is double-promised between a matinee and an
evening show. Confirming a booking requires the provision confirmed,
delivering requires it delivered. Cancelling a requested booking is
free; cancelling a confirmed one forfeits by days before curtain —
14+ free, 7–13 half the fee, inside a week the whole fee. Cancelling
the provision itself cancels its live bookings with no forfeit.
Delivered (or forfeited) bookings are invoiced once and paid against
the invoice, never beyond what is owed. A provider with live
bookings cannot be deactivated.

## Coverage targets, workload and costs

```bash
cuelight --actor "Sam Stage" access target-set HAMLET captioned 50
cuelight access gaps HAMLET
cuelight access workload
cuelight access costs HAMLET
```

A **coverage target** sets the share of a production's performances
that should carry a kind; `gaps` shows actual coverage, the
performances needed (rounded up) and the shortfall. `workload`
reports each provider's bookings, invoiced fees, payments and
outstanding balance; `costs` totals committed, invoiced, paid and
outstanding access spend for one production, by kind.
