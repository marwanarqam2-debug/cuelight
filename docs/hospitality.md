# Corporate hospitality and premium packages

The `hospitality` command group sells hosted parties around a
performance: a space (suite, lounge, private bar) bundled with a
per-person package for a client organisation. It is distinct from
concessions (bar sales), venue hire (the room alone), group bookings
(blocks of seats) and patron giving. Money is integer USD cents;
deposit, tax and refund rates are basis points.

## Spaces and packages

`hospitality space-add VENUE CODE NAME CAPACITY --kind --hire-fee`
registers a space; `space-status` opens, maintains or closes it
(live holds block taking a space away) and `space-fee` reprices the
hire fee for future bookings. `hospitality package-add CODE NAME
PRICE MAX_GUESTS VALID_FROM` registers a package (tier
standard/premium/vip, what is included, minimum guests, optional
production link, validity end, tax rate). Packages start `draft`,
go `on_sale`, can be `withdrawn` and relisted, and never return to
draft. `package-price` changes the per-person price; existing
bookings keep the price, hire fee and tax rate they snapshotted.

## Bookings

`hospitality booking-add CODE VENUE SPACE PACKAGE PERFORMANCE_ID
ORGANISATION CONTACT GUESTS DEPOSIT_DUE BALANCE_DUE` opens an
**enquiry** against a real box-office performance. The space must
sit at the performance's venue, a production-linked package must
match the performance's production, the performance date must fall
inside the package validity window, guests must fit the package
limits and the space capacity, and the balance must fall due before
the performance. The total is guests × per-person price + hire fee
+ add-ons, plus tax on that subtotal; the deposit is a percentage
of the total (25% by default).

`hospitality hold CODE DATE --hold-days N` moves an enquiry to
**provisional**, holding the space: one space hosts at most one
held or confirmed party per performance, while enquiries compete
freely and expired holds stop blocking. `hold-extend` extends a
live hold and `expire-holds DATE` releases lapsed holds back to
enquiry. `hospitality confirm CODE DATE` confirms once the deposit
is paid in full and before the hold lapses. After the performance,
`fulfil` records the actual headcount (balance settled first) and
`no-show` leaves the balance collectable.

## Guests, add-ons and requirements

`hospitality guests CODE N DATE` reprices the party; the new total
may not drop below money already paid — record an approved refund
first. `addon-add`/`addon-remove` manage champagne, programmes,
parking passes and hosts at snapshotted unit prices on live
bookings only. `requirement-set`/`requirement-remove` record
dietary and access needs; each counts at most the whole party.
Guest numbers lock a set number of days before the performance
(`--final-days`, default 7): inside that window guest and
requirement changes need `--manager-override NAME`, and the override
cannot be the booker.

## Payments, cancellation and invoices

`hospitality pay CODE KIND AMOUNT DATE REFERENCE` ledgers a
`deposit`, `balance` or `refund` with method and reference. Deposit
entries cannot exceed the deposit due in aggregate; balances wait
for the deposit unless they settle the booking in full; nothing
overpays the total. Every refund needs a reason and an approver who
is neither the booker nor the person recording it; a refund on a
live booking is an adjustment that cannot drop a confirmed booking
below its deposit.

`hospitality cancel CODE DATE REASON --refund-approved-by NAME`
cancels under the tiered policy, refunding a share of net money
paid by days before the performance: 90% at 30+ days, 50% at
14–29, 25% at 7–13, nothing inside a week, exact to the cent. A
credit note (`CN-YYYY-NNNN`) is raised when money is due back, and
the refund is then paid down with `pay ... refund` entries.

`hospitality invoice-issue CODE ISSUED DUE` invoices a provisional,
confirmed, fulfilled or no-show booking in full, numbering
`INV-YYYY-NNNN` per year of issue. While an invoice is live the
booking price is frozen; `invoice-void NUMBER REASON APPROVER`
voids an unpaid invoice (approver neither issuer nor voider) so
the booking can reprice and re-invoice under the next number.
Payments covering the invoice total mark it paid automatically.
Cancelling credits a live invoice when a refund is due and voids
an unpaid one when none is.

## Reports

- `hospitality pipeline DATE` — bookings, guests and value by
  status, pipeline value, holds expiring/expired and stale
  enquiries (exit 1 while expired holds sit unreleased).
- `hospitality revenue` — recognised revenue (confirmed,
  fulfilled, no-show) by package, space and performance month,
  with pipeline value kept separate.
- `hospitality outstanding DATE` — deposit shortfalls and balances
  per booking, with overdue flags (exit 1 while any balance is
  overdue).
- `hospitality utilisation FROM TO` — per space, booked
  performances against the venue's performances in the window.
- `hospitality refunds` — cancellations by policy tier: due, paid,
  outstanding and retained (exit 1 while refunds are outstanding).
- `hospitality digest DATE` — one-screen position: pipeline,
  recognised revenue, overdue money, refunds outstanding and the
  next 30 days of parties (exit 1 while balances are overdue).

Hospitality tables are included in export/import (schema 66).
