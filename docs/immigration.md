# Artist immigration and work permits

Company travel is [travel.md](travel.md); whether an international
artist may legally do the engagement at all lives here. The house
holds a **sponsor licence** with a rating and a finite
**certificate of sponsorship** allocation. A **visa application**
ties a person to a production and an engagement window on a route —
creative worker, skilled worker, global talent, permitted paid
engagement, student, other. One live application per person per
overlapping engagement: a second overlapping draft is a conflict,
not a queue.

```bash
cuelight immigration licence-add lic1 "Grand Theatre" --officer "House Manager"
cuelight immigration licence-status LIC1 active 2022-01-05 \
    --licence-number SPONSOR-1 --issued-on 2022-01-01 \
    --expires-on 2030-01-01 --rating A --allocation 2
cuelight immigration application-add visa1 ANA creative_worker \
    2022-09-01 2022-12-31 --production HAMLET --licence LIC1 \
    --job-title "Principal actor" --passport-country Brazil \
    --passport-expires 2028-01-01
```

## Certificates, dependants and fees

Sponsored routes need a certificate assigned from the licence
allocation before submission. Assigning consumes allocation;
withdrawing an unused certificate returns it; a certificate left
unused for ninety days expires and its allocation is spent.
**Dependants** ride on the main application — a child dependant is
under eighteen at the engagement start.

Fees are quoted from the route: the application fee plus the
immigration health surcharge, charged per started six-month block
of engagement validity, for the main applicant and each dependant
alike. `fees-charge` records every quoted line not already charged.
The surcharge is refundable on refusal or withdrawal; the
application fee never is.

```bash
cuelight immigration dependant-add VISA1 "Sam Spouse" spouse 1990-01-01
cuelight immigration quote VISA1
cuelight immigration certificate-assign VISA1 cos1 REF-1 2022-06-01
cuelight immigration fees-charge VISA1 2022-06-02
cuelight immigration fee-advance FEE-1-APPLICATION paid 2022-06-03
cuelight immigration fee-advance FEE-1-HEALTH paid 2022-06-03
```

## Submission, decisions and appeals

Submission is gated on the licence being active, a certificate
assigned and in date, the route salary floor, the passport
outliving the engagement by six months, and the quoted fees being
paid or waived. `check-submission` answers the same question
without submitting and exits 1 listing every reason. Biometrics
follow submission; a decision grants a **validity window** —
coverage gaps against the engagement are reported on the
application, not hidden — or refuses with reasons and an appeal
deadline (fourteen days in country, twenty-eight out). An allowed
appeal returns the case for a fresh decision and cancels surcharge
refunds. Withdrawal returns an unused certificate's allocation.
Curtailment shortens a grant when an engagement ends early; ended
grants expire in a sweep. Arrival is recorded inside the validity
window.

```bash
cuelight immigration check-submission VISA1 2022-06-10
cuelight immigration application-submit VISA1 2022-06-10
cuelight immigration application-biometrics VISA1 2022-06-12
cuelight immigration application-decide VISA1 granted 2022-07-01 \
    --valid-from 2022-08-15 --valid-until 2027-01-31
cuelight immigration application-arrival VISA1 2022-08-25
```

## Right to work and sponsor duties

A **right-to-work check** records who checked what, the outcome and
when permission ends, with a follow-up thirty days before expiry
by default. The `cover` command answers whether a person may work
a whole window: granted permission and a clear check must both
cover it, and the check must predate the window. Sponsor
**reporting events** — arrival, no-show, change of circumstances,
absence, early termination, address change — fall due ten days
after they happen, and lateness is recorded in days.

```bash
cuelight immigration rtw-record ANA online_share_code clear 2022-08-20 \
    --permission-until 2027-01-31 --application VISA1
cuelight immigration cover ANA 2022-09-01 2022-12-31
cuelight immigration event-record arrival 2022-08-25 --application VISA1
cuelight immigration event-report 1 2022-08-30
```

## Reports

The expiry horizon spans licences, visas, right-to-work checks and
passports; the pipeline groups applications by route and status;
costs totals fee money by production, paid net of refunds;
allocation shows certificate usage per licence.

```bash
cuelight immigration horizon 2022-12-01 --within-days 180
cuelight immigration pipeline
cuelight immigration costs
cuelight immigration allocation
```
