# Facilities maintenance

The `maintenance` command group runs the building: maintainable
assets with service intervals, the contracts that cover them, work
orders, and the compliance picture. It complements safety (see
[safety.md](safety.md)) — safety tracks risk; maintenance tracks the
plant that keeps the house legal and running.

## Assets

An asset is a piece of plant at a venue — HVAC, electrical,
plumbing, rigging, fire systems, lifts, stage machinery — with a
service interval in days and a criticality (`low`, `normal`, `high`,
`safety`). The next due date derives from the last service (or from
installation when never serviced), so it is always known. Retired
assets leave the due list.

```bash
cuelight --actor "Sam Stage" maintenance asset-add GRAND AHU1 \
    "Air handling unit 1" hvac --location Roof --installed-on 2024-01-15 \
    --interval-days 180 --last-serviced-on 2022-03-01 --criticality high
cuelight --actor "Sam Stage" maintenance asset-add GRAND FIRE1 \
    "Fire alarm panel" fire --interval-days 365 --criticality safety
cuelight maintenance asset-list GRAND
```

## Contracts and service records

A contract covers one category at a venue for a term, with a number
of included visits and a response time. Recording a service inside
the term consumes a visit and charges nothing; once the visits run
out — or outside the term — the recorded cost is charged. A failed
service does not reset the due clock: the asset stays due. The
certificate reference is kept with the record as inspection
evidence.

```bash
cuelight --actor "Sam Stage" maintenance contract-add GRAND HVAC26 CoolAir hvac \
    2022-01-01 2022-12-31 --annual 3000 --visits 2 --response-hours 24
cuelight --actor "Sam Stage" maintenance service GRAND AHU1 2022-08-20 \
    --contractor CoolAir --cost 450 --certificate CA-9
cuelight maintenance services GRAND AHU1
```

## Work orders

Work orders are planned, reactive or inspection jobs with priority
and a strict lifecycle: open → scheduled → in progress → completed,
with on-hold and cancelled branches. Planned and inspection orders
must name an asset; completing one writes the service record
(contract coverage applied) and rolls the asset's due date in the
same transaction. Actual cost defaults to the estimate; downtime is
captured for reactive work.

```bash
cuelight --actor "Sam Stage" maintenance wo-add GRAND "Annual fire inspection" \
    2022-08-15 --kind inspection --asset FIRE1 --scheduled-on 2022-09-01 \
    --contractor SafeCo --estimate 300
cuelight --actor "Sam Stage" maintenance wo-status 1 in_progress
cuelight --actor "Sam Stage" maintenance wo-status 1 completed \
    --on 2022-09-01 --actual 300 --certificate FIRE-CERT-1
cuelight maintenance wo-list GRAND --open
```

## Reports

`report due` lists overdue and soon-due assets, safety-critical
first. `report backlog` shows open work orders by priority with age
and estimate exposure. `report spend` totals a window by category
and contractor, separating covered visits and reactive cost with
downtime. `report compliance` gives the compliant share of active
assets and where the overdue ones sit.

```bash
cuelight maintenance report due --as-of 2022-09-15 --within-days 30
cuelight maintenance report backlog --as-of 2022-09-15
cuelight maintenance report spend --since 2022-08-01 --until 2022-08-31
cuelight maintenance report compliance --as-of 2022-09-15
```
