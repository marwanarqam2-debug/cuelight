# Volunteers

Front of house runs on paid staff (see [foh.md](foh.md)); the people
who usher for love of it are a separate register with its own rules.
A volunteer applies, is interviewed, is checked — a DBS or background
check recorded with its reference and expiry, plus two received
references — is trained in safeguarding and fire safety, and only
then goes active, with an emergency contact and at least one role on
file. Suspension remembers where it came from, leaving cancels every
future sign-up, and a leaver may rejoin at applied with their history,
hours and badges intact. A barred check suspends a live volunteer at
once.

```bash
cuelight volunteer apply vol1 "Vol One" vol1@example.org 2022-01-05 \
    --date-of-birth 1990-04-02 --emergency-name "Kin Person" \
    --emergency-phone "0100 555" --roles usher --skills languages
cuelight volunteer interview VOL1 2022-01-07 --interviewer "House Manager"
cuelight volunteer reference-add VOL1 "Ref One" 2022-01-05
cuelight volunteer reference-decide 1 received 2022-01-09
cuelight volunteer check-record VOL1 dbs_enhanced clear 2022-01-10 \
    --reference DBS-1 --expires-on 2027-01-09
cuelight volunteer checked VOL1 2022-01-11
cuelight volunteer trained VOL1 2022-01-13
cuelight volunteer activate VOL1 2022-01-14
```

## Training

Courses carry a validity in months — twelve by default, zero for a
completion that never expires. A passed completion expires the day
before the same date that many months on, so safeguarding passed on
31 January 2022 runs to 30 January 2027. Failed attempts are recorded
but never satisfy a requirement, and retiring a course leaves existing
completions to expire on their own dates.

```bash
cuelight volunteer course-create safe1 "Safeguarding basics" safeguarding
cuelight volunteer course-create aid1 "First aid" first_aid --validity-months 36
cuelight volunteer training-record VOL1 SAFE1 2022-01-12 --assessor "Trainer"
cuelight volunteer training-list VOL1
```

## Shifts and sign-ups

An opportunity is a shift offer, linked to a performance (starting
within six hours of curtain, venue inherited) or standalone — a tour,
workshop or fundraiser. Each role on it has a capacity and its own
gates: a background check in date on the shift date, a training kind
current on the shift date, a required skill, a minimum age. Per-shift
travel and meal expense caps ride on the opportunity.

Signing up checks, in order, that the opportunity is open and inside
its deadline (two hours before the shift by default), the volunteer
is active and holds the role, the check and training gates pass on
the shift date, the shift does not overlap another confirmed shift,
the volunteer's minimum rest (eleven hours by default) holds either
side, and the ISO week's shifts stay inside their weekly-hours cap
(sixteen by default). A full role waitlists on request; a freed place
promotes the earliest waitlisted volunteer who still passes every
gate, skipping anyone whose check has since lapsed. The eligibility
command answers the same question without signing anyone up, and
exits 1 with every reason when the answer is no.

```bash
cuelight volunteer opportunity-create hamlet-ushers "Hamlet ushers" \
    2022-10-01T18:00 2022-10-01T22:30 --performance-id 12
cuelight volunteer opportunity-role-add HAMLET-USHERS usher --capacity 4
cuelight volunteer opportunity-role-add HAMLET-USHERS access_host \
    --capacity 1 --training first_aid --skill sign_language --min-age 18
cuelight volunteer opportunity-open HAMLET-USHERS 2022-09-01
cuelight volunteer eligibility VOL1 HAMLET-USHERS usher 2022-09-02
cuelight volunteer signup VOL1 HAMLET-USHERS usher 2022-09-02
cuelight volunteer signup VOL2 HAMLET-USHERS usher 2022-09-02 --waitlist
```

## Attendance, strikes and recognition

Attendance credits actual check-in to check-out time, capped an hour
past the scheduled end; arriving more than fifteen minutes late
reclassifies an attended shift as late. A no-show is two reliability
strikes and cancelling inside twenty-four hours is one; three live
strikes inside 180 days suspend the volunteer automatically and
cancel their future sign-ups. Strikes can be voided on appeal, which
clears the count without undoing a suspension — reinstatement is a
separate, deliberate step. Credited hours award badges at 10, 25, 50,
100, 250 and 500 hours, each exactly once.

```bash
cuelight volunteer attendance 1 attended 2022-10-01 \
    --checked-in 2022-10-01T17:55 --checked-out 2022-10-01T22:40
cuelight volunteer signup-cancel 2 2022-09-30 --at 2022-09-30T20:00 \
    --reason "Ill"
cuelight volunteer strike-void 2 --note "Hospital evidence seen"
cuelight volunteer milestones --volunteer VOL1
```

## Expenses

Travel and meal claims sit against an attended shift, inside the
opportunity's per-kind cap counting every claim not rejected (so a
rejection frees room again), within thirty days of the shift, with a
receipt reference above $25. A claim is approved or rejected by a
different actor than its submitter, then paid with its payment
reference. Money is integer cents throughout, as everywhere.

```bash
cuelight volunteer claim-submit 1 exp1 travel 12.00 2022-10-02 \
    --description "Bus fare"
cuelight --actor "Priya Front" volunteer claim-approve EXP1 2022-10-03
cuelight volunteer claim-pay EXP1 2022-10-06 --reference BACS-1
```

## Reports

Coverage lists every open role's capacity, sign-ups, shortfall and
coverage percentage, worst shortfalls first, filterable to one
performance. The expiry horizon shows checks and training running
out inside a window, overdue items included. Hours summarises
credited time and paid expenses per volunteer over a period, and
reliability shows attendance outcomes against live strikes.

```bash
cuelight volunteer coverage --performance-id 12
cuelight volunteer expiry 2022-12-15 --within-days 30
cuelight volunteer hours 2022-10-01 2022-10-31
cuelight volunteer reliability 2022-11-01
```
