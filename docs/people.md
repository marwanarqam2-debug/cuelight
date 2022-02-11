# People, contracts, casting and availability

## People

The roster holds everyone the house engages, tagged by discipline
(actor, director, stage manager, musician, front of house, ...).
Email is unique. People are deactivated rather than deleted, and
deactivation is refused while signed/active contracts exist.

## Contracts

A contract engages one person on one production as cast, crew,
creative, musician or front-of-house, for a date range, with a weekly
fee and/or per-performance fee in integer cents (the CLI takes
`900` or `900.50`). At least one fee must be non-zero. Lifecycle:

```
draft -> offered -> signed -> active -> completed
                 \-> declined     \-> terminated
```

Signing is the checked moment:

- an **exclusive** contract (either the new one or an existing
  signed/active one) blocks overlapping engagements for that person;
- recorded **unavailability** overlapping the contract blocks signing.

`contract estimate --performances N` prices a contract as
`ceil(days/7) * weekly + N * per-performance`.

## Casting

Casting attaches people to roles as **principal**, **understudy**,
**alternate** or **swing**, via offers that are confirmed, declined or
withdrawn. Confirmation requires a signed/active cast contract on the
production. Rules:

- one confirmed principal per role, except ensemble roles;
- nobody principals two roles in the same production;
- the principal cannot understudy their own role;
- cut roles cannot be offered or confirmed.

`casting list` prints the cast list plus coverage **gaps**: roles with
no principal, and roles flagged understudy-required with no confirmed
understudy/alternate/swing.

## Availability

Unavailability periods (filming, holiday, another engagement) are
recorded per person. `availability check` answers whether a proposed
range conflicts (exit 1 with the conflicting records, 0 when clear) —
the same check rehearsal scheduling uses.
