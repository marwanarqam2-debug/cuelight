# Stage armoury and weapons custody

Pyrotechnics live in [fx.md](fx.md) and fight choreography in
[choreo.md](choreo.md); licensed stage weapons and blank
ammunition, and the chain of custody around them, live here. A
**store** is a secure location at a venue with a capacity and an
inspection regime: a failed inspection quarantines the store and
nothing issues from it until a pass is recorded. An **armourer**
holds a certificate with an expiry; only an armourer whose
certificate is current on the day may issue, receive, transfer or
decommission a weapon. A **weapon** — blank-firing pistol,
revolver, rifle or shotgun, edged, deactivated, other — carries
its serial and licence numbers, calibre, store and proof due date.

```bash
cuelight armoury store-add safe1 "Main safe" --venue GRAND --capacity 3
cuelight armoury store-inspect SAFE1 2022-01-10 pass --inspector Licensing
cuelight armoury armourer-add arm1 "Arm One" CERT-1 2022-01-01 2028-01-01
cuelight armoury weapon-add pistol1 blank_pistol SAFE1 SN-1 \
    --calibre 9mm --acquired-on 2022-01-15 --purchase 500
cuelight armoury lot-add lot1 9mm 100 2022-02-01 2027-02-01 --unit-cost 0.25
```

## Custody and blank reconciliation

**Custody** issues one weapon to a named holder for a performance
or rehearsal window, drawing blanks from a lot of matching calibre
that is in date and in stock. Issue is blocked while the weapon is
quarantined, in maintenance or overdue proof, while its store is
quarantined, while the armourer's certificate is not current, or
while it has open incidents. Return reconciles the blanks exactly:
fired plus returned plus misfired must equal issued. A shortfall is
accepted only with a discrepancy note, which opens an incident and
quarantines the weapon; misfires and damage reported on return
(`--damage-note`) do the same, as does any incident already open
against the weapon. Late returns record
their minutes. Unreturned custody past its due-back time is
reported worst first.

```bash
cuelight armoury issue PISTOL1 ANA 2022-09-01T18:00 2022-09-01T23:00 \
    --armourer ARM1 --production HAMLET --lot LOT1 --blanks 10
cuelight armoury return 1 2022-09-01T22:30 --armourer ARM1 \
    --fired 6 --returned 4
cuelight armoury overdue 2022-09-02T01:00
```

## Blank lots

Blank ammunition arrives in lots by calibre with an expiry and a
unit cost. Stock reconciliation is exact: available is received
less fired, misfired, out on custody, lost and written off;
returned blanks go back into stock, lost ones never do. `stock
--by-calibre` totals the same reconciliation per calibre. Damaged stock is written off against
available quantity, and a suspect lot is quarantined until
released — never past its expiry.

```bash
cuelight armoury lot-write-off LOT1 2022-09-02 --quantity 5 \
    --note "Water damaged"
cuelight armoury stock
```

## Incidents, maintenance and decommissioning

An **incident** — misfire, accidental discharge, damage,
discrepancy, loss, near miss — quarantines the weapon until an
armourer other than the reporter closes it; closing the last open
incident returns it to store. Reporting a weapon lost marks its
open custody lost and opens a loss incident. **Maintenance** records return the weapon to service or keep it
quarantined; only proof and inspection records push the proof due
date out a year -- a plain service leaves the proof clock standing,
and no maintenance returns a weapon with open incidents to service.
**Decommissioning** is irreversible and needs a method and
certificate; it is blocked while the weapon is issued or has open
incidents. Transfers between stores are armourer-supervised and
respect destination capacity.

```bash
cuelight armoury incident-record PISTOL1 damage 2022-09-02T10:00 \
    --description "Grip cracked"
cuelight --actor "Priya Front" armoury incident-advance 1 closed 2022-09-03 \
    --armourer ARM1 --note "Grip replaced"
cuelight armoury maintenance-record PISTOL1 proof 2022-10-05 \
    --performed-by "Proof house" --cost 120
cuelight armoury weapon-decommission PISTOL1 2022-11-01 deactivated \
    --armourer ARM1 --certificate DC-1
```

## Reports

Stock reconciles every lot with its value; overdue lists custody
still out; the expiry horizon spans armourer certificates, weapon
proof dates, store inspections and blank lots; history shows one
weapon's custody, incidents and maintenance together.

```bash
cuelight armoury stock
cuelight armoury horizon 2022-12-01 --within-days 180
cuelight armoury history PISTOL1
```
