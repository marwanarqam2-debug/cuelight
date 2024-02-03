# Grants and funding agreements

Fundraising from donors is [giving.md](giving.md); money that arrives
under a funding agreement, with conditions and the possibility of
clawback, lives here. A **funder** (arts council, local authority,
trust, foundation, corporate, lottery) runs **programmes** with an
opening date, a deadline, minimum and maximum awards, a minimum
assessment score and a **match-funding rate**: the share of the
*total* project cost the house must find from elsewhere.

```bash
cuelight grant funder-add ace "Arts Council" arts_council
cuelight grant programme-add prog1 ACE "Project grants" project \
    2022-01-01 2022-03-01 1000 100000 --match-percent 20
cuelight grant programme-status PROG1 open 2022-01-02
```

## Applications and eligibility

An application asks for a grant against a total project cost, with
match pledged, optionally tied to a production. Eligibility is exact
integer-cent arithmetic: the required match is the ceiling of the
match share of the total, the request must sit inside the programme
band and must not exceed the total less the required match, and
request plus pledged match must not over-fund the project.
Submission is gated on the programme being open and the deadline;
the `eligibility` command answers the same question without
submitting, and exits 1 listing every reason when the answer is no.
Drafts can be revised; submitted applications are frozen.

Assessment scores an application and records a recommendation. Only
a *fund* recommendation at or above the programme minimum score
shortlists it, and only a shortlisted application can be awarded —
never above the amount requested and never below the programme
minimum. Cancelling a programme withdraws every live application.

```bash
cuelight grant application-add app1 PROG1 "Hamlet tour" 80000 100000 \
    --match-pledged 20000 --production HAMLET
cuelight grant eligibility APP1 2022-02-01
cuelight grant application-submit APP1 2022-02-01
cuelight grant application-assess APP1 2022-03-10 \
    --assessor Panel --score 80 --recommendation fund
cuelight grant award-offer APP1 awd1 80000 2022-03-15 \
    2022-04-01 2027-03-31 --accept-by 2022-04-15
cuelight grant award-accept AWD1 2022-03-20
```

## Awards, conditions and milestones

An award is offered, accepted by its accept-by date (or declined,
which returns the application to shortlisted for a fresh offer),
then active. Its match requirement rescales to the amount actually
awarded: the smallest match whose share of grant-plus-match reaches
the programme rate. **Conditions** are precedent, subsequent,
reporting or financial; meeting one needs evidence, and a breached
condition suspends the award at once. **Milestones** mark delivery
points that tranches can hang on.

## Tranches and drawdown gates

Tranches split the award exactly once — by percentage shares summing
to 100, allocated by largest remainder so the cents sum to the
award, or by explicit amounts. A tranche is claimed, then paid,
only when every earlier tranche is settled, its milestone is
achieved, precedent conditions are met, no reporting obligation is
overdue, verified evidenced **spend** covers the money already paid
plus this tranche, and verified **match** keeps pace: the same
proportion of the match requirement as the drawdown reaches of the
award. In-kind match counts only up to half the match requirement.
Spend and match are verified by a different actor than the
submitter; spend falls inside the award period, and spend above
$25,000 needs an evidence reference.

```bash
cuelight grant milestone-add AWD1 open "Opening night" 2022-09-01
cuelight grant tranches-schedule AWD1 --shares 50,50 --milestones none,OPEN
cuelight grant spend-add AWD1 sp1 2022-05-01 40000 production --evidence EV-1
cuelight --actor "Priya Front" grant spend-decide SP1 verified 2022-05-05
cuelight grant match-add AWD1 m1 "Box office" cash 20000 2022-04-02
cuelight grant match-advance M1 received 2022-04-03
cuelight --actor "Priya Front" grant match-advance M1 verified 2022-04-04
cuelight grant tranche-claim 1 2022-05-10
cuelight grant tranche-pay 1 2022-05-15 --reference BACS-1
```

## Reports, variations and clawback

**Reporting obligations** (interim, final, financial, audience,
evaluation) fall due through the award; late submission is recorded
in days, an overdue report blocks further drawdown, and acceptance
is never by the submitter. **Variations** — amount, dates, scope,
match rate — are requested and decided one at a time, never by the
requester; an approved amount change rescales the last unclaimed
tranche and recomputes the match requirement, and never drops the
award below money already claimed or paid.

**Clawback** demands repayment of paid money (underspend, breach,
ineligible spend, duplicate funding), never more in total than was
paid. A demand suspends the award; repayment comes in instalments
and the balance can be waived or written off. **Completion** needs
every tranche paid or cancelled and no report outstanding;
**closure** additionally needs the final report accepted, clawback
settled, and any unspent paid money covered by clawback.
Termination cancels unclaimed tranches.

```bash
cuelight grant report-schedule AWD1 fin1 final 2027-04-30
cuelight grant report-submit FIN1 2027-04-15
cuelight --actor "Priya Front" grant report-accept FIN1 2027-04-20
cuelight grant variation-request AWD1 dates 2022-06-01 \
    --reason "Tour slipped" --new-ends 2027-06-30
cuelight grant clawback-demand AWD1 cb1 1000 underspend 2022-10-01 2022-11-01
cuelight grant clawback-repay CB1 1000 2022-10-10
cuelight grant award-complete AWD1 2027-04-21
cuelight grant award-close AWD1 2027-04-22
```

## Reports

The pipeline groups applications by programme and status with
requested totals and average scores; the portfolio shows every award
with drawdown, spend, match and clawback totals; obligations lists
conditions, milestones, reports and clawbacks due or overdue inside
a horizon; funders summarises each funder's programmes,
applications, awards and money.

```bash
cuelight grant pipeline
cuelight grant portfolio
cuelight grant obligations 2022-07-01 --within-days 90
cuelight grant funders
```
