# Privacy and data-protection governance

Patron service cases are [patron.md](patron.md), campaigns are
[marketing.md](marketing.md), accessibility services are
[access.md](access.md); whether the house may hold, use, share and
keep personal data at all lives here.

## Processors and processing activities

A **data processor** (ticketing platform, mailing house, payroll
bureau) starts as a prospect with no data-processing agreement. The
DPA moves `none` → `sent` → `signed` (with an expiry and a review
date twelve months out) and can be renewed or marked expired;
expiring the DPA under an active processor suspends it in the same
step. A processor cannot go active without a signed, unexpired DPA,
and one processing outside the domestic list (GB) also needs a
transfer mechanism — adequacy, standard contractual clauses, or a
derogation — recorded before activation.

A **processing activity** is one row of the record of processing:
purpose, lawful basis, data categories, retention in months, an
owner, and optionally the processor that works it. Activation is
gated, and the same gates are re-evaluated by `activity-check` and
the `register` report, so an approval ageing or a DPA expiring under
a live activity shows up as a failing gate rather than silence:

- a linked processor must be active with a signed, unexpired DPA;
- special-category or large-scale processing needs an approved
  DPIA whose review date has not passed;
- a consent-basis activity must name the consent purpose it relies
  on (and only a consent-basis activity may).

Retention is arithmetic: `retention-for ACTIVITY CREATED_ON` adds
the retention months to a record's creation date, clamping to the
end of a shorter month (31 January plus one month is 28 February).

```bash
cuelight privacy processor-add mailco "Mail Co" "email delivery" \
    --country DE --transfer-mechanism scc --sub-processors 2
cuelight privacy dpa-status MAILCO signed 2022-01-10 --expires-on 2028-01-09
cuelight privacy processor-status MAILCO active 2022-01-11
cuelight privacy activity-add news "Season newsletter" "marketing" \
    consent contact,behavioural 24 "Box Office" \
    --processor MAILCO --consent-purpose marketing_email
cuelight privacy activity-activate NEWS 2022-01-12
cuelight privacy register 2022-06-01
```

## DPIAs

A **data protection impact assessment** is drafted for an activity,
submitted with its mitigations on the record, and decided by
someone other than its author — nobody marks their own assessment.
Approval sets a review date twelve months out; once that passes,
the activity's gate fails until a fresh DPIA is approved. Rejection
needs its reasons recorded.

```bash
cuelight privacy dpia-add dpia1 access-scheme --author "Sam Stage" \
    --risk-level high --mitigations "encryption at rest; role-based access"
cuelight --actor "Priya Front" privacy dpia-submit DPIA1 2022-02-01
cuelight --actor "Priya Front" privacy dpia-decide DPIA1 approved 2022-02-05
```

## Consents and suppression

**Consent** is per person and purpose (`marketing_email`,
`marketing_sms`, `marketing_post`, `photo_use`, `research`), with
one live grant at a time: refreshing supersedes the old row,
withdrawing keeps it, and re-granting after a withdrawal starts a
new row, so the history is never edited. A grant older than
twenty-four months is stale and needs refreshing.

**Suppression entries** are the hard stop: an opt-out, complaint,
deceased, gone-away or legal entry for a normalised email, phone or
postal value beats any consent, however fresh. Deceased and legal
entries can never be lifted by hand; the rest lift with a recorded
reason. `can-contact` answers the combined question and exits 1
listing every reason; `consent-summary` counts granted, withdrawn,
stale and suppressed per purpose so a list that looks consented but
is unusable is visible.

```bash
cuelight privacy consent-grant ANA marketing_email box-office 2022-01-15
cuelight privacy suppression-add email ana@example.com opt_out 2022-03-01
cuelight privacy can-contact ANA marketing_email 2022-03-02   # exits 1: suppressed
cuelight privacy consent-summary 2022-03-02
```

## Subject requests, legal holds and fees

A **subject request** (access, erasure, rectification, portability,
restriction, objection) falls due thirty days after receipt. It may
be extended once, by sixty days from the original due date, only if
the extension and its reason are recorded before that date.
Identity must be verified before work starts and before anything is
fulfilled. Fulfilment records a response summary and how many
records were affected; refusal needs grounds. `overdue-requests`
lists open requests past due with days late and exits 1.

Erasure is blocked by an active **legal hold** on the person or by
a recorded retention obligation (an open contract, an unexpired
order) noted on the request. Holds scope to exactly one of a person
or an activity and release with a reason. A fee may only be charged
for a manifestly unfounded or repeat request — ordinary requests
are free — and an outstanding fee blocks fulfilment until paid or
waived.

```bash
cuelight privacy request-add req1 ANA erasure 2022-04-01
cuelight privacy request-verify REQ1 2022-04-03 "passport at box office"
cuelight privacy request-start REQ1 2022-04-04
cuelight privacy request-fulfil REQ1 2022-04-20 "marketing profile erased" \
    --records-affected 12
cuelight privacy overdue-requests 2022-05-15
```

## Disposal reviews

A **disposal review** records what happened to records that fell
due under an activity's retention rule, one review per activity and
period: deleted, anonymised, or retained with a reason and a next
review no more than twelve months out. Deleting or anonymising
under an active legal hold on the activity is refused; retaining
under a hold is the honest action. `retention-due` lists active and
retired activities whose review is due or has never happened —
retiring processing does not retire the duty to dispose of what it
collected.

## Data breaches

A **breach** record opens at discovery and the seventy-two-hour
regulator clock runs from there; the deadline and any lateness are
computed, not asserted. Containment and regulator notification can
happen in either order. Closing needs containment, a root cause and
lessons; medium- and high-risk breaches must have notified the
regulator, and high-risk breaches must also have told the affected
people. A low-risk breach may close on containment alone.
`breach-clock` shows open breaches against the deadline, most
urgent first, and exits 1 when one is overdue unnotified.

```bash
cuelight privacy breach-add br1 "mailing list exported to wrong address" \
    2022-05-01T09:30 confidentiality --affected-count 420 --risk high
cuelight privacy breach-contain BR1 2022-05-01T11:00
cuelight privacy breach-notify-regulator BR1 2022-05-02T10:00 --reference ICO-123
cuelight privacy breach-notify-subjects BR1 2022-05-03
cuelight privacy breach-close BR1 2022-05-10T12:00 \
    --root-cause "export preset included the full list" \
    --lessons "exports now need a second pair of eyes"
cuelight privacy breach-clock 2022-05-02T09:30
```

`processor-horizon` lists DPA expiries and processor reviews
falling due in a window, overdue ones first by date. Every
mutation needs `--actor` and writes an audit row in the same
transaction; `--json` works on every command.
