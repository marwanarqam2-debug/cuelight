# Group sales contracts

Block bookings signed ahead of time, where an ordinary group order
sells seats in one go. A **contract** names an organisation and
contact, a ticket class, a contracted seat count (minimum 10) and a
contracted price per seat that may not exceed the class price.

Seats are **allocated** across performances while the contract is a
`draft`; drafts hold no inventory. **Signing** requires every
contracted seat allocated, the **deposit** (default 25% of the
contracted total) paid, and room in the house: sold/held tickets
plus seats committed to other live contracts count against each
performance's capacity.

The balance falls due by the **final-count deadline**, which must
precede every allocated performance. The organisation reports a
**final count** per performance (never above its allocation; extra
seats go through the box office). **Finalising** before the deadline
requires every count; on or after it, unreported allocations count
as taken in full. Released seats return to general sale.

An **attrition clause** (default 80%, rounded up) floors the bill:
settlement charges `max(final count, attrition floor)` seats at the
contracted price. Overpayment is refunded to the cent, underpayment
topped up, and only an exactly-paid bill can **settle**.

**Cancellation**: drafts cancel free with a full refund. Signed
contracts forfeit by days before the earliest performance — 60+ days
free, 30–59 half the deposit, 7–29 the whole deposit, inside a week
the deposit plus half the remaining contract value. Excess paid is
refundable; a shortfall stays payable.

Reports list contracts needing a deposit or final count
(`deadlines`, overdue first) and group revenue per production.

```bash
cuelight --actor "Sam Stage" group contract-add HAMLET SCHOOL-1 \
  "Riverside School" "Pat Head" pat@riverside.example STANDARD 40 40.00 \
  2022-11-06 --deposit-percent 25 --attrition-percent 80
cuelight --actor "Sam Stage" group allocate HAMLET SCHOOL-1 12 25
cuelight --actor "Sam Stage" group allocate HAMLET SCHOOL-1 13 15
cuelight --actor "Sam Stage" group pay HAMLET SCHOOL-1 400.00 --paid-on 2022-09-01
cuelight --actor "Sam Stage" group sign HAMLET SCHOOL-1 --on 2022-09-02
cuelight group show HAMLET SCHOOL-1
cuelight --actor "Sam Stage" group final-count HAMLET SCHOOL-1 12 20
cuelight --actor "Sam Stage" group final-count HAMLET SCHOOL-1 13 10
cuelight --actor "Sam Stage" group finalise HAMLET SCHOOL-1 --on 2022-11-05
cuelight --actor "Sam Stage" group refund HAMLET SCHOOL-1 320.00 --paid-on 2022-11-22
cuelight --actor "Sam Stage" group settle HAMLET SCHOOL-1 --on 2022-11-22
cuelight group deadlines --as-of 2022-10-20
cuelight group revenue HAMLET
```
