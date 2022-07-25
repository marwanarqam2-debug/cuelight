# Venue hire

Dark nights earn money when the building is hired out. The `hire`
command group manages hireable spaces, the clients who book them, and
the bookings themselves — with computed quotes, deposits, extras,
cancellation fees and refunds.

## Spaces and clients

A **space** belongs to a venue and may be linked to a real stage
(`--stage`). It has a kind (`stage`, `foyer`, `studio`, `bar`,
`meeting`, `other`), a capacity, an hourly rate and/or a day rate,
and a minimum booking length in hours. A space with live
(provisional or confirmed) bookings cannot be retired.

A **client** (`company`, `individual`, `charity`, `public`, `other`)
may carry a standing discount percentage, applied to the space quote
(never to extras).

```bash
cuelight --actor "Sam Stage" hire space-add GRAND FOYER "Grand Foyer" foyer \
    --capacity 200 --hourly-rate 100 --day-rate 800 --min-hours 3
cuelight --actor "Sam Stage" hire client-add ACME "Acme Ltd" \
    --email events@acme.example --discount 10
```

## Bookings and quotes

A booking starts as an **enquiry** and walks
`enquiry -> provisional -> confirmed -> completed`, or `cancelled`
from any live state. The quote is computed, never typed:

- **Hourly**: billable hours are the window rounded up, floored at
  the space minimum, times the hourly rate.
- **Day**: part-days of twelve hours, rounded up, times the day rate.
- Less the client's discount, plus any **extras** (staffing,
  equipment, catering, cleaning, security), each quantity × unit
  price. Adding or removing an extra refreshes the total and the
  deposit due.

Attendees may not exceed the space capacity. Enquiries hold nothing;
once a booking is provisional or confirmed it blocks its space
against overlapping bookings and — when the space is linked to a
stage — against performances, whose occupied window runs from
doors-open to curtain-down (the production runtime, or two hours
when no runtime is recorded). Back-to-back bookings are fine.

```bash
cuelight --actor "Sam Stage" hire booking-add HIRE-1 GRAND FOYER ACME \
    "Product launch" 2022-11-10T18:00 2022-11-10T22:30 --attendees 120
cuelight --actor "Sam Stage" hire booking-status HIRE-1 provisional
cuelight --actor "Sam Stage" hire extra-add HIRE-1 catering "Canapes" 25 --quantity 4
```

## Deposits, payments, completion

Each booking carries a deposit percentage (25% by default) of the
total. Confirmation is refused until the deposit is paid in full.
Payments are classified automatically as `deposit` while the deposit
is outstanding and `balance` afterwards, and are capped at the
outstanding balance. Completion requires an explicit `--as-of` at or
after the booking's end, and payment in full.

```bash
cuelight --actor "Sam Stage" hire pay HIRE-1 112.50 2022-10-01
cuelight --actor "Sam Stage" hire booking-status HIRE-1 confirmed
cuelight --actor "Sam Stage" hire booking-status HIRE-1 completed --as-of 2022-11-10T23:00
```

## Cancellation and refunds

Cancelling needs a `--reason` and an `--as-of` moment. An enquiry
cancels free. A provisional or confirmed booking pays a fee scaled
by the notice given, as a share of the total: free at thirty days or
more, 25% at fourteen days, 50% at seven days, and the full total
inside a week. Whatever was paid beyond the fee is reported as
refund due; `hire refund` returns money (capped at what was taken)
and reduces the refund due on a cancelled booking.

## Reports

- `hire report utilisation --since DATE --until DATE` — bookings,
  booked hours and revenue per space over the window.
- `hire report outstanding` — live bookings still owing money, with
  deposit and total outstanding.
- `hire report upcoming --as-of DATETIME [--days N]` — provisional
  and confirmed bookings starting in the window, with expected
  revenue.
