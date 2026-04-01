# Operators and the mutation gate

By default `--actor` is a self-declared accountability label: any
name may mutate, and the name is written to the audit trail. The
operator registry lets a house tighten that. Register the people
(or service accounts) who may mutate, turn the requirement on, and
from then on every mutation's `--actor` must be the **code** of an
active registered operator.

## Registering operators

```bash
cuelight --db house.db --actor "Sam Stage" operator add SAM "Sam Stage" --role admin
cuelight --db house.db --actor SAM operator add ADA "Ada Box Office"
cuelight --db house.db --actor SAM operator add VIC "Vic Auditor" --role viewer
cuelight --db house.db operator list [--active|--inactive] [--role ROLE]
cuelight --db house.db operator show SAM
cuelight --db house.db --actor SAM operator deactivate ADA
cuelight --db house.db --actor SAM operator activate ADA
```

Codes are stored upper-case and matched case-insensitively against
`--actor`. Roles are `admin`, `operator` and `viewer`; a `viewer`
may be registered and audited but can never mutate. Registering,
activating and deactivating are themselves audited mutations, so
while the requirement is on they need a registered actor too.

## Turning the requirement on

```bash
cuelight --db house.db operator require status
cuelight --db house.db --actor SAM operator require on
cuelight --db house.db --actor SAM operator require off
```

The bootstrap rule: `require on` only works when the acting
`--actor` is already an active, non-viewer registered operator, so
the switch cannot be flipped before anybody is registered. Turning
it off likewise needs an actor who passes the gate. With the
requirement on, a mutation by an unregistered actor is refused
with `operator_not_registered`, a deactivated operator with
`operator_inactive`, and a viewer with `operator_read_only` — in
each case the whole transaction rolls back, so a refused mutation
leaves no trace in the data (and none in the audit trail). An
operator cannot deactivate themselves while the requirement is on;
deactivation is always done by somebody else, which also means the
last active operator can never lock the house out.

Enforcement sits at the audit chokepoint: every mutation records
its actor through `audit.record` inside the same transaction, and
that check refuses unregistered actors before the audit row (and
therefore the change) commits. `db.mutate` also accepts an actor
and checks it before opening the transaction where callers pass
one.

## What this is not

This is an accountability gate, not authentication. There are no
passwords or tokens: anyone who can run the CLI can claim a
registered code, and anyone with write access to the database file
can edit the registry or the `settings` flag directly. It protects
against accidents and casual misuse on a shared terminal, and makes
the audit trail's actor a controlled vocabulary; it does not
replace filesystem permissions. See [SECURITY.md](../SECURITY.md).

The registry travels with export/import (`operators` is an export
table); the `require_operator` setting does not — it is local
policy, so an imported house starts with the gate off and turns it
on deliberately.
