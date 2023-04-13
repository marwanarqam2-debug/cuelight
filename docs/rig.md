# Lighting rig and patch

The physical rig behind the cue sheet.

**Positions** are a stage's hanging points (FOH bar, LX bars, booms,
ladders, floor) with a fixture capacity and a safe working load.
**Fixtures** are the lantern stock: type, wattage, weight, DMX
footprint, and status (`available`, `faulty`, `retired`).
**Dimmer circuits** carry an amp rating and voltage; usable load is
derated to 80% for continuous use.

Rigging a fixture for a production enforces: one rigging per fixture
per production, unique channel numbers, DMX footprints inside
1..512 with no overlap in the same universe, position capacity and
safe load, and circuit headroom. Faulty or retired fixtures cannot
be rigged, and a focus check recorded as `faulty` flags the fixture
automatically.

```bash
cuelight --actor "Sam Stage" rig position GRAND MAIN LX1 "LX1 bar" \
  --capacity 12 --max-load-grams 120000
cuelight --actor "Sam Stage" rig circuit GRAND MAIN DIM-1 10
cuelight --actor "Sam Stage" rig fixture PROF-1 profile 750 --weight-grams 9000
cuelight --actor "Sam Stage" rig hang HAMLET GRAND MAIN PROF-1 LX1 1 \
  --dmx 1 --circuit DIM-1 --colour L201 --purpose "Act 1 key"
cuelight rig channels HAMLET     # channel list
cuelight rig patch HAMLET        # patch sheet, universe/address order
cuelight --actor "Sam Stage" rig focus HAMLET 1 --checked-on 2022-09-15
cuelight rig report HAMLET       # exit 1 while unpatched/unfocused/faulty
```
