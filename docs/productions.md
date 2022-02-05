# Seasons, productions, scripts and roles

## Seasons

A season (`S26`) spans a date range and moves only forward:
`planning -> announced -> active -> closed`. It cannot close while any
of its productions is still live, and no new production can join a
closed season. Overlapping seasons are allowed, so a festival can run
inside a main season.

## Productions

A production (`HAMLET`) may belong to a season; when opening/closing
dates are set they must fall inside that season. Its lifecycle is a
state machine:

```
proposed -> approved -> casting -> rehearsing -> tech -> previews
         -> running -> closed
```

`cancelled` is reachable from any state before `running`; `tech` can
fall back to `rehearsing` and `previews` back to `tech`. Guards:

- entering `casting` requires at least one active role;
- entering `previews`/`running` requires an assigned stage;
- a stage can only be assigned while the venue is `open` and the stage
  `active`, and never once the show is running;
- `closed`/`cancelled` productions are frozen (no script/role edits).

## Script

Acts and scenes are numbered uniquely per production/act. Each scene
carries page and estimated-minute counts; `script show` rolls them up
per act and compares the script estimate with the advertised runtime
and interval count, which is how a stage manager spots a show that is
running long before previews.

## Roles

A role is a character (`OPHELIA`) with casting requirements: age range,
singing/dancing, ensemble, and whether an understudy is required.
Roles are cut, never deleted, so casting and contract history stays
intelligible after a rewrite.
