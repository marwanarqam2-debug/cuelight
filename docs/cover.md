# Cover: understudies, alternates and swings

Casting says who *could* go on; cover runs the night itself —
absences, who actually went on, and what they earned for it.

## Terms

Cover terms are negotiated per production: the flat fee each kind of
cover earns for going on, the notice an assignment needs, and a
rolling seven-day cap on how often one person may cover (0 = no cap).

```bash
cuelight cover terms-set HAMLET --understudy-fee 150 --alternate-fee 120 \
    --swing-fee 100 --emergency-fee 200 --notice-hours 12 --max-per-week 2
cuelight cover terms-show HAMLET
```

Renegotiating terms never moves a fee already snapshotted on an
assignment.

## Absences and assignments

```bash
cuelight cover absence 1 HAMLET --reason illness --reported-at 2022-09-30T10:00
cuelight cover assign 1 BEN --assigned-at 2022-09-30T10:00
cuelight cover status 1 confirmed
cuelight cover board 1
```

An absence reports the confirmed principal of a role out of one
performance; one live absence per role per night. It can be
cancelled (principal recovered) or declared `uncovered`.

Assigning puts a person on. The kind defaults to their confirmed
cover casting for the role (understudy, then alternate, then swing).
An **emergency** cover is any other confirmed cast member stepping
up — ensemble principals may, but a principal of another role may
not, since that would leave their own role empty. The cover must
not be absent that night, must not already cover another role, must
be available on the date, and must hold a signed cast contract
covering it. Assignments inside the notice window need
`--emergency`. The weekly cap counts assigned/confirmed/performed
covers in the seven days up to the performance.

Assignments move `assigned -> confirmed -> performed`, with
`cancelled` and `no_show` exits that reopen the absence. Confirming
marks the absence covered. Performing requires the curtain to have
passed; the snapshotted fee is then payable exactly once:

```bash
cuelight cover status 1 performed --now 2022-10-01T22:00
cuelight cover pay 1 2022-10-03
```

## Reports

- `cover board PERFORMANCE` — per role: principal, absence, cover,
  who is on tonight, and which roles are still uncovered.
- `cover report person CODE [--since --until]` — cover history,
  performed count by kind, earned/paid/unpaid fees, no-shows.
- `cover report production CODE` — absences, cover rate, reasons,
  emergency covers, fees earned/paid/unpaid, busiest covers.
- `cover report readiness CODE` — roles with no principal, and
  roles flagged `understudy_required` with no confirmed cover cast.
