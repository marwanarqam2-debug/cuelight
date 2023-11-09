# Company health

**Practitioners** — physiotherapists, osteopaths, vocal coaches,
doctors, psychologists, massage therapists — carry a session fee and
length. An **episode** is one person's injury, illness, vocal or
mental-health problem, optionally tied to the production it happened
on, with a fitness state stage management actually uses: `fit`,
`modified` (light duties, mark the dance) or `unfit`.

```bash
cuelight health practitioner-add physio1 "Pat Physio" physio \
    pat@clinic.example --fee 80.00 --minutes 45
cuelight health episode-add ivy injury "Rolled ankle in the fight call" \
    2022-09-20 --fitness unfit --body-area "left ankle" --production HAMLET
cuelight health appointment-book PHYSIO1 ivy 2022-09-21T10:00 --episode 1
cuelight health appointment-attend 1
cuelight health appointment-invoice 1 2022-09-22 INV-1
cuelight health appointment-pay 1 80.00 2022-09-23
cuelight health fitness 2022-09-25
cuelight health episode-fitness 1 modified --note "Mark the dance" \
    --expected-return 2022-10-05
cuelight health episode-fitness 1 fit
cuelight health episode-clear 1 2022-10-04 --note "Cleared for lifts"
cuelight health episode-close 1
cuelight health practitioners
cuelight health production-cost HAMLET
cuelight health long-episodes 2022-10-25 --min-days 28
cuelight health outstanding
```

## Episodes and clearance

An episode walks `open -> under_treatment -> cleared -> closed`.
Booking an appointment against it (or recording a fitness change)
moves it under treatment. Clearing requires the person to be back to
`fit` first and a written clearance note, so nobody returns to full
duties on a verbal nod; a cleared episode's fitness is settled, and
it closes only once no appointments remain booked.

## Appointments and charges

Neither side may double-book: overlapping live appointments for the
practitioner or the person are refused (back-to-back is fine), an
inactive practitioner takes no new bookings, and a practitioner with
booked sessions cannot be deactivated. An appointment against a
closed episode, or another person's episode, is refused.

Attended appointments and no-shows charge the full fee; cancelling
inside 24 hours charges half (rounded up), earlier cancellation is
free. Charged appointments are invoiced once and paid against that
invoice, never beyond what is owed.

## Reports

`fitness` lists who is unfit or on modified duties on a date, so
cover can be planned before the half-hour call. `practitioners`
shows workload, charges and no-show rate per practitioner.
`production-cost` attributes treatment charges to the production an
episode happened on. `long-episodes` flags live episodes open past a
threshold. `outstanding` splits charged-but-uninvoiced from
invoiced-but-unpaid money.
