# Charity and board governance

The `governance` command group runs the venue's board: trustees and
their terms, committees, meetings with quorum and voting, the
register of interests, statutory filings, and the risk register. It
is distinct from finance (budgets and invoices) and giving
(fundraising): here the unit is the governing body and its legal
duties. Money is integer USD cents throughout.

## Trustees and rotation

`governance trustee-add CODE NAME EMAIL APPOINTED TERM_ENDS [--role
chair|vice_chair|treasurer|secretary|trustee] [--terms-served N]
[--max-terms N]` appoints a serving trustee. Officer roles are held
by one serving trustee at a time, one email holds one serving seat,
and a single term lasts at most five years. `trustee-reappoint CODE
NEW_TERM_ENDS` extends a trustee into a further term — refused once
they have served their maximum terms, when they must retire by
rotation instead. `trustee-role` moves a trustee between roles
keeping officers unique, and `trustee-leave CODE
retired|resigned|removed DATE REASON` frees the seat, ends committee
memberships, and is refused while the trustee owns live risks.

## Committees and meetings

`committee-add CODE NAME [--kind finance|audit|artistic|nominations|
remuneration] [--quorum-percent P] [--quorum-minimum N]` registers a
committee with its own quorum rule: a fraction of the eligible body
with an absolute floor (the floor never exceeds the body itself).
`committee-member-add COMMITTEE TRUSTEE JOINED [--member-role chair]`
seats a serving trustee — one chair per committee — and
`committee-dissolve` ends memberships and cancels scheduled
meetings.

`meeting-add CODE TITLE DATETIME [--committee CODE]` schedules a
full-board meeting, or a committee meeting when a committee is
named. The board's quorum is half the serving trustees, at least
three; a committee's comes from its active members who are serving
trustees on the day. `attendance MEETING TRUSTEE
present|apologies|absent` records only trustees entitled to sit in
that meeting on its date. `meeting-hold CODE DATE` snapshots the
serving count and quorum required, so later appointments cannot
rewrite whether a past meeting was quorate. `minutes-approve`
freezes attendance and agenda once every item is settled;
`meeting-cancel` withdraws proposed items with it.

## Agenda items, votes and conflicts

`agenda-add CODE MEETING TITLE [--kind decision|discussion|
information] [--counterparty ORG] [--proposer CODE] [--seconder
CODE] [--special-majority]` adds an item. A decision item needs a
proposer and a different seconder, both entitled to sit in the
meeting. `interest-declare CODE TRUSTEE ORGANISATION NATURE DATE
[--valid-until DATE] [--agenda-item CODE]` enters a declaration of
interest: it conflicts its trustee on the named item directly, or on
any item whose counterparty organisation matches while the
declaration covers the meeting date. `interest-withdraw` stops it
blocking votes.

`agenda-decide CODE FOR AGAINST ABSTENTIONS DATE` votes a decision
item at its held meeting. The meeting must be quorate, proposer and
seconder must be present and unconflicted, conflicted trustees are
struck from the eligible pool (which must itself still meet quorum),
and ballots cast may not exceed that pool. The outcome is computed,
never asserted: a simple majority of votes cast, two thirds for a
special-majority item, and a tie fails. `agenda-settle CODE
deferred|withdrawn|noted DATE` settles items without a vote.

## Statutory filings

`filing-add CODE annual_return|annual_accounts|tax_return|
trustee_notification PERIOD_ENDS` opens a filing whose deadline is
computed from the period end: annual return and accounts ten
calendar months on (clamped to the month), tax return twelve months,
trustee notification thirty days. One filing of each kind per period
end. `filing-file CODE DATE REFERENCE` marks it submitted and prices
lateness on an escalating scale — $150 within thirty days, $375 to
ninety, $750 to one hundred and eighty, $1,500 beyond — in integer
cents.

## Risk register

`risk-add CODE TITLE OWNER LIKELIHOOD IMPACT REVIEW_DUE [--category
financial|operational|compliance|reputational|safeguarding|artistic]
[--mitigation TEXT] [--residual-likelihood N] [--residual-impact N]`
enters a risk owned by a serving trustee, scored likelihood times
impact (1–25: low, medium, high, extreme), with an optional residual
score after mitigation that may not exceed the inherent score.
`risk-review` rescores a live risk and sets the next review date,
`risk-handover` moves it to another serving trustee, and
`risk-close CODE accepted|closed DATE REASON` formally accepts or
closes it. A live risk past its review date is overdue.

## Reports

- `governance board AS_OF [--expiring-within-days N]` — serving
  trustees by role, independence share, quorum, missing officers,
  terms expiring and rotation due.
- `governance attendance-report` — held meetings quorate, and each
  trustee's present/apologies/absent record with attendance rate.
- `governance filings-report AS_OF [--due-within-days N]` — pending,
  overdue (exit 1 while any), due soon, penalties paid and exposure.
- `governance risks-report AS_OF [--top N]` — live risks by band,
  the worst of them, and overdue reviews (exit 1 while any).
- `governance digest AS_OF` — one-screen position (exit 1 while a
  filing is overdue, a risk review is overdue, or a trustee is due
  to rotate).

Governance tables are included in export/import (schema 71).
