# Payroll and timesheets

The `payroll` command group prices people's time, collects timesheets
and runs pay. Contracts (see [people.md](people.md)) stay the
engagement record; pay rates are the pricing record, and a weekly rate
can be seeded straight from a contract's weekly fee.

## Pay rates

A rate is `hourly` or `weekly`, effective-dated, and optionally scoped
to one production — a production rate beats a general one when both
cover a day. Overlapping rates for the same person and scope clash.
Each rate carries an overtime multiplier (default 150%) and a minimum
performance call (default 180 minutes).

```bash
cuelight --actor "Sam Stage" payroll rate-add ALICE hourly 20 2022-09-01
cuelight --actor "Sam Stage" payroll rate-add BOB weekly 400 2022-09-01 --production HAMLET
cuelight --actor "Sam Stage" payroll rate-from-contract 3
cuelight payroll rate-list --person ALICE
```

## Timesheets

Entries record decimal hours by kind (`rehearsal`, `performance`,
`tech`, `office`, `travel`), optionally against a production, contract
or performance (the production is inherited and checked). Nobody logs
more than sixteen hours in a day. Entries walk
`draft -> submitted -> approved`, or `rejected` and back to `draft`;
only draft/rejected entries can be deleted. `entry-approve-all`
approves everything pending, optionally per person or up to a date.

```bash
cuelight --actor "Sam Stage" payroll entry-add ALICE 2022-09-07 rehearsal 7.5 --production HAMLET
cuelight --actor "Sam Stage" payroll entry-approve-all --until 2022-09-13
cuelight payroll week ALICE 2022-09-09
```

`payroll week` summarises a Monday-start week: worked minutes by kind,
billed minutes (performance calls floored at the minimum call),
straight time and overtime beyond 40 billed hours.

## Pay runs

A run sweeps every approved, unpaid entry in its period and locks
those entries to the run. Gross is computed per person and production:

- the first 40 billed hours of each week are straight time; beyond
  that, overtime at the rate's multiplier, allocated chronologically;
- hourly rates pay per billed minute;
- a weekly rate pays its fee once per week with any weekly-rated
  work, plus overtime beyond 40 hours at the fee's hourly equivalent
  (fee / 40) times the multiplier.

A run refuses to start when an approved entry has no covering rate.
Runs walk `draft -> approved -> paid`; a draft can be refreshed to
pick up newly approved time or cancelled to release its entries.
After approval, entries are locked for good. Deductions (tax, pension,
union) are percentages of gross, capped at 100% combined.

```bash
cuelight --actor "Sam Stage" payroll run-create SEP-W1 2022-09-07 2022-09-13 \
    --tax-percent 20 --pension-percent 5 --union-percent 1
cuelight payroll run-show SEP-W1
cuelight payroll payslip SEP-W1 ALICE
cuelight --actor "Sam Stage" payroll run-status SEP-W1 approved
cuelight --actor "Sam Stage" payroll run-status SEP-W1 paid --pay-date 2022-09-18
```

## Reports

`payroll report productions --run CODE` totals gross payroll cost per
production for a run. `payroll report unpaid` lists approved time no
run has claimed yet, per person.
