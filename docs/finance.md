# Budgets and invoicing

A **budget** belongs to a production and breaks its money into
category lines (cast/crew fees, venue, set, costume, props, lighting,
sound, marketing, royalties, other). Each line carries three numbers
that must never be confused: *planned*, *committed* and *actual*. An
**invoice** is a bill from a payee, optionally charged against a
budget — and through its lines, against specific budget lines.

```bash
cuelight finance budget-add HAM26 HAMLET "Hamlet 2022" --contingency-percent 10
cuelight finance budget-line-add HAM26 set --planned 1000 --description "Set build"
cuelight finance budget-status HAM26 approved
cuelight finance invoice-add INV1 "Timber Co" --budget HAM26 --tax-percent 10
cuelight finance invoice-line-add INV1 Plywood 25 --quantity 4 --budget-line 1
cuelight finance invoice-issue INV1 2022-09-15
cuelight finance invoice-pay INV1 40 2022-09-20
cuelight finance budget-variance HAM26
cuelight finance aging 2022-10-16
cuelight finance production-cost HAMLET
```

## Budgets

A contingency percentage rides on top of the planned total. Budgets
walk `draft -> approved -> locked -> closed`: approving needs at
least one line with planned money and freezes planned amounts
(committed and actual may still move, but no new lines and no
contingency change); locking freezes everything, including new
invoices. `budget-variance` shows per-category planned / committed /
actual, remaining headroom, percentage spent and over-budget flags.

## Invoices

Lines are quantity x unit price; tax is a percentage of the subtotal,
rounded half up. An invoice may name a budget, a production, both
(they must agree) or neither. Issuing requires at least one line and
a positive total, defaults to 30-day terms, and posts each linked
line's amount into that budget line's *actual* exactly once.

Payments cannot exceed the outstanding balance and cannot predate
the issue date. A part payment moves the invoice to
`partially_paid`; paying in full settles it. `invoice-overdue`
sweeps issued/partly-paid invoices past their due date into
`overdue`, where they stay — even after a part payment — until paid
in full. Voiding is only possible before any payment, and reverses
the budget-actual posting.

## Reports

`aging` buckets outstanding balances by days past due (current,
1-30, 31-60, over 60). `production-cost` brings the components
together for one production: budget planned/actual, invoice paid and
outstanding, royalty statement due/paid/balance, contract fee
estimates (weekly fees over each signed/active contract's span plus
per-performance fees for performed nights) and completed
front-of-house payroll. Components can overlap — a royalty may also
sit in a budget line — so they are reported side by side rather than
summed into a single misleading total; only invoices plus royalties
are combined as the outstanding figure.
