# Venues, stages and seating plans

## Model

- A **venue** is a building or site (`GRAND`), with a lifecycle:
  `open` -> `dark` (temporarily no performances) -> `closed`. A venue
  cannot be closed while it still has active stages.
- A **stage** is a performance space inside a venue (`MAIN`, `STUDIO`),
  typed as proscenium, thrust, in-the-round, black box or outdoor, with
  optional dimensions and a **licensed capacity** from the fire licence.
  Stages move `active` <-> `maintenance`, and `retired` stages must pass
  through `maintenance` before returning to `active`.
- A **seating section** (`STALLS`, `CIRCLE`, `BOX-L`) belongs to a stage.
- **Seats** are physical chairs, generated one row at a time:
  `seat add-row GRAND MAIN STALLS A 24 --accessible 1,24 --companion 2,23`
  creates `A1`..`A24`. Rows are additive: re-adding an existing row label
  is a conflict, so a plan is never silently overwritten.

## Rules

- Codes are unique at each level and normalised to upper case.
- Accessible and companion flags cannot overlap on the same seat, and
  flagged numbers must fall inside the row being generated.
- The number of `available` seats on a stage may not exceed its licensed
  capacity (when set) — checked both when generating rows and when a
  seat returns from `out_of_service`.
- Seats can be `available`, `out_of_service` (broken, awaiting repair)
  or `removed` (taken out of the plan). Only `available` seats count
  against the licence and, later, can be sold.
- Retired stages and closed venues refuse new sections, seats and stages.

Every change requires `--actor` and lands in the audit trail
(`cuelight audit --entity venue`).
