# Production notes

Director's and DSM's notes as auditable work, not lost email.

A **notes session** belongs to one production and optionally to the
performance that produced it. It walks `open -> issued -> closed`:
issuing needs at least one note, and closing is refused while any
major or show-stopper note is unresolved.

Each **note** has a department, a severity (`info`, `minor`, `major`,
`show_stopper`), an optional scene reference validated against the
script breakdown, an optional assignee and a due date. Without an
explicit due date the severity sets one: show-stopper same day, major
+2 days, minor +7, info +14.

Notes advance `open -> acknowledged -> actioned -> verified`, with
`wont_fix` from open/acknowledged only and always with a reason. The
person who actioned a note cannot verify their own fix.

```bash
cuelight --actor "Sam Stage" notes session HAMLET TECH-1 --kind tech --held-on 2022-09-10
cuelight --actor "Sam Stage" notes add HAMLET TECH-1 lighting "Act 1 blackout is late" \
  --severity major --assignee LX1 --act 1 --scene 1
cuelight --actor "Sam Stage" notes session-status HAMLET TECH-1 issued
cuelight --actor "Lux One" notes advance HAMLET TECH-1 1 acknowledged --on 2022-09-11
cuelight --actor "Lux One" notes advance HAMLET TECH-1 1 actioned --on 2022-09-12 \
  --resolution "Replaced the dimmer"
cuelight --actor "Sam Stage" notes advance HAMLET TECH-1 1 verified --on 2022-09-13
cuelight notes overdue HAMLET --as-of 2022-09-20   # exit 1 if a show-stopper is overdue
cuelight notes report HAMLET                      # backlog by department/assignee, hotspots
cuelight notes sheet HAMLET TECH-1                # the session call sheet
```
