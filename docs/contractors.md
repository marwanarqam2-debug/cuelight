# Contractors and permit-to-work

The `contractor` command group is the estates gate for external
companies working on site: the companies approved to come through the
stage door, their compliance documents, their named workers with
competency cards and site inductions, and the permits to work that
authorise a specific job in a specific area for a specific window.
`maintenance` records who services the plant and `safety` holds the
venue's own risk assessments; this group decides who may work, where,
and under what paperwork.

## Companies

`contractor company-add CODE NAME TRADE [--contact-name NAME]
[--contact-email EMAIL] [--contact-phone PHONE] [--notes TEXT]`
approves a company onto the site list. Trades are `electrical`,
`mechanical`, `building`, `rigging`, `scenic`, `cleaning`,
`catering`, `security` and `other`. A live company's name is recorded
once.

`company-status CODE approved|suspended|removed` suspends,
reinstates or removes a company. Removal is final and is refused
while live permits remain — suspend instead. Suspension blocks new
permits, naming workers and signing in, and flags the company's live
permits in the digest; workers already signed in may still sign out
and their permit may still complete.

## Compliance documents

`contractor document-add CODE COMPANY KIND REFERENCE FROM TO
[--coverage AMOUNT] [--notes TEXT]` records one document. Kinds are
`public_liability_insurance`, `employers_liability`,
`risk_assessment`, `method_statement` and `licence` (licence or
accreditation). Only the insurance kinds carry a coverage amount,
and they must state one. Adding a document of a kind supersedes the
previous current document of that kind — renewal never deletes
history, and the superseded code is reported.

Every company must hold current public-liability and
employer's-liability insurance, a risk assessment and a method
statement; `working_at_height`, `electrical` and `confined_space`
permits additionally demand a `licence` document. House minimum
cover is $1,000,000 public liability and $500,000 employer's
liability: a current policy under the floor blocks permit issue
exactly like a lapsed one, and `document-show` states whether the
floor is met.

## Workers and inductions

`contractor worker-add CODE COMPANY NAME [--role ROLE]
[--card-number NUMBER --card-expires-on DATE] [--induction-on DATE]
[--induction-months N]` registers a named worker. A competency card
is a number and an expiry together, or neither, and a live card
number belongs to one worker. `worker-induct CODE DATE [--months N]`
records or renews the site induction (twelve months by default);
`worker-card CODE NUMBER DATE` records or replaces the card.
Workers walk `active -> suspended -> active` or to `left` (final);
nobody is suspended or recorded as left while signed in on site.

A worker may only be named on a permit when their company is
approved, they are active, their induction covers the whole permit
window, and — for `hot_works`, `working_at_height`, `electrical` and
`confined_space` work — they hold a competency card covering the
window too.

## Permits to work

`contractor permit-add CODE COMPANY AREA KIND DESCRIPTION STARTS_AT
ENDS_AT [--isolations TEXT] [--precautions TEXT]
[--fire-watch-minutes N]` drafts a permit of at most seven days.
Kinds are `hot_works`, `working_at_height`, `electrical`,
`confined_space` and `general`. Drafting already demands an approved
company; electrical and confined-space permits must state their
isolations, hot-works, height and confined-space permits their
precautions, and hot works a fire watch of at least thirty minutes
(other kinds carry none).

`permit-worker-add PERMIT WORKER` names one of the company's workers
on a draft (eligibility checked then and again at issue);
`permit-worker-remove` strikes one. `permit-issue CODE AT` judges
everything at the moment of issue and refuses, naming the rule,
when:

- the company is not approved, or the permit names no workers;
- a required document is missing, does not cover the whole window,
  or is insured under the house minimum;
- a named worker is no longer eligible (suspended, induction or
  card not covering the window);
- a named worker is already committed to an overlapping live
  permit; or
- an incompatible live permit overlaps the same area. Same-kind
  overlap in one area is refused except for `general` permits, which
  may run side by side; the incompatibility matrix additionally
  keeps hot works away from confined spaces, electrical work and
  work at height, confined spaces away from electrical work, and
  work at height away from general work underneath it. Areas compare
  case-insensitively, and back-to-back windows do not overlap.

## Attendance and closing out

`permit-sign-in PERMIT WORKER AT` signs a named worker in (up to
thirty minutes before the window, never after it ends); the first
sign-in moves the permit `issued -> active`. `permit-sign-out`
signs them out — running past the window end is recorded as an
overrun. `permit-no-show PERMIT WORKER AT` records a worker who
never arrived, once the window has started.

`permit-complete CODE AT` completes the permit once every named
worker is signed out or no-show; an issued permit whose workers all
no-showed completes from `issued`. For hot works the fire watch must
have elapsed after the last actual sign-out — the watch, not the
paperwork, sets the earliest completion. `permit-cancel CODE
[--reason TEXT]` cancels a draft or issued permit, or an active one
once nobody is signed in. `permit-expire CODE AT` expires an issued
permit whose window passed unused; an active permit past its window
stays active and overdue until it is closed out properly.

## Reports

- `contractor expiry-report AS_OF [--within-days N]` — current
  documents expiring inside the window (already-expired flagged)
  and inductions needing attention, including workers never
  inducted; exits 1 when anything is listed.
- `contractor board AT` — the day's issued, active and completed
  permits at a moment: live now, workers on site, overdue, never
  signed into, and area conflicts re-checked against the matrix;
  exits 1 on conflicts or overdue work.
- `contractor compliance-report AS_OF` — per company: document
  states (valid, missing, expired, underinsured), licence state,
  inducted workers and permit counts; exits 1 when an approved
  company is non-compliant.
- `contractor digest AT` — approved and suspended companies, live
  permits, workers on site, documents expiring within thirty days,
  induction attention, approved-but-non-compliant companies, live
  permits under suspended companies, issued permits nobody signed
  into, and overdue active work; exits 1 when anything needs
  attention.
