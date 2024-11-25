# Literary management and new writing

The `literary` command group runs the literary department: writers,
unsolicited script submissions with reader reports, commissions paid
by milestone, draft deliveries, workshops/readings, and options.
Money is integer USD cents; percentages are basis points.

## Writers and submissions

`literary writer-add PERSON` registers a roster person carrying the
`writer` discipline (contact and agent details stay on the person
record), with an optional `--pen-name`. `literary submission-add
WRITER TITLE RECEIVED_ON` logs a script with genre, page/cast size
and a turnaround target in days (`--target-days`, default 90).
Submissions move `received -> in_reading -> shortlisted / rejected /
optioned`, or `withdrawn` by the writer. `literary reader-report`
records one report per reader (score 1-10, recommendation, summary);
a writer cannot report on their own script, and shortlisting needs
reports from **two different readers**. Rejection needs a reason
category (`not_for_us`, `cast_size`, `budget`, `similar_work`,
`quality`, `rights`, `timing`, `other`). One live submission per
writer and title.

## Commissions and milestones

`literary commission-add CODE WRITER TITLE FEE EDITOR SIGNED_ON
--first-due ... --second-due ... --final-due ...` contracts a writer,
optionally from a shortlisted/optioned submission
(`--submission-id`). The fee splits over signing / first draft /
second draft / final milestones (`--signing-percent` etc., default
25% each); percentages must sum to 100% and amounts allocate exactly
to the cent, the final milestone taking the rounding remainder.
Draft milestones need a delivered draft before acceptance;
acceptance is separation of duties — neither the writer's editor nor
the writer can accept — and each milestone is paid exactly once
against a payment reference. Paying the last milestone completes the
commission. `literary commission-cancel` records a kill fee as a
percentage of the *unpaid* balance and waives unpaid milestones;
`literary kill-fee-pay` settles it once.

## Drafts, notes, workshops and readings

`literary draft-deliver COMMISSION SUBMITTED_ON PAGES WORDS
--milestone first_draft` records a numbered draft; a milestone draft
takes the milestone deadline (one draft per milestone) and lateness
is measured in days. Interim drafts may carry `--deadline`.
`literary draft-note` adds a reader/dramaturg verdict
(accept/revise/reject). `literary reading-schedule DRAFT_ID KIND
DATE ROOM CAST_SIZE` schedules a workshop or reading — never before
the draft was submitted — and `literary reading-complete` records
the outcome: proceed, revise or abandon.

## Options

`literary option-add CODE WRITER FEE STARTS_ON MONTHS` options a
shortlisted submission (`--submission-id`, which moves it to
`optioned`) or a commissioned play (`--commission`); exactly one
source, one live option per script. Expiry is calendar months from
the start. `literary option-renew` extends a live option from its
current expiry for a further fee (ledgered); an expired option can
neither renew nor exercise. `literary option-exercise CODE
PRODUCTION DATE` links a real production; `literary option-lapse`
returns an optioned script to the shortlist.

## Reports

- `literary pipeline AS_OF` — submissions by status, median
  turnaround of decided scripts, overdue count.
- `literary overdue-submissions AS_OF` — undecided scripts past
  their turnaround target (exit 1 while any).
- `literary overdue-deliveries AS_OF` — draft milestones past due
  undelivered, plus drafts delivered late (exit 1 while any overdue).
- `literary money` — committed/paid/outstanding and kill fees per
  commission (exit 1 while money is outstanding).
- `literary options-expiring AS_OF --within-days N` — live options
  expiring in the window plus already-expired ones (exit 1 if any).
- `literary writer-history PERSON` and `literary report AS_OF` — a
  writer's full record and the one-screen digest.

Literary tables are included in export/import (schema 65).
