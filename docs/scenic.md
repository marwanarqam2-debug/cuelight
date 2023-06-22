# Scenic builds

A set is built, not bought off a shelf. Each element — a flat, a
platform, a staircase, a flown piece — belongs to a production and
walks a lifecycle: `designed -> in_build -> painting -> ready ->
installed -> struck -> stored` (or `disposed`). Work happens in
workshops with a bench capacity, so only so many elements can be in
build or paint at once.

```bash
cuelight scenic workshop-add GRAND CARP "Carpentry Shop" carpentry 3
cuelight scenic element-add HAMLET DECK "Main deck" platform \
    --estimate 2500.00 --fire-rating treated
cuelight scenic element-workshop HAMLET DECK GRAND CARP
cuelight scenic element-status HAMLET DECK in_build
cuelight scenic task-add HAMLET DECK carpentry "Frame the deck" \
    --assignee SAM --planned-minutes 480 --due 2022-09-10
cuelight scenic task-start 1
cuelight scenic task-done 1 2022-09-09 --actual-minutes 450
cuelight scenic cost-add HAMLET DECK materials 900.50 2022-09-03 \
    --reference INV-9
cuelight scenic element-status HAMLET DECK ready
cuelight scenic signoff-add HAMLET DECK structural IVY pass 2022-09-19
cuelight scenic signoff-add HAMLET DECK fire IVY pass 2022-09-19
cuelight scenic readiness HAMLET 2022-09-20
cuelight scenic move-plan HAMLET DECK fit_up 2022-09-20T08:00 --crew 4
cuelight scenic move-complete 1 2022-09-20T12:00
cuelight scenic report HAMLET 2022-09-21
```

## Tasks gate readiness

An element becomes `ready` only when it has at least one build task
and every live task is done. Tasks carry a kind (carpentry,
metalwork, paint, finish, electrical, rigging, inspection), an
assignee, planned minutes and a due date; blocking one needs a
written reason, and `task-list --overdue-as-of DATE` names what is
slipping. Starting an element in a full workshop is refused rather
than silently over-committing the shop, and a workshop cannot close
while elements sit on its benches.

## Sign-offs gate the stage

Installation happens through a completed `fit_up` move, and the
move refuses until the safety sign-offs the element's kind demands
are in place and unexpired: structural for anything people stand on
(platform, staircase, revolve section, truck), rigging for anything
that flies (a flown piece also needs a recorded weight before it is
even registered), and fire for everything facing the audience — a
`certified` fire rating stands in for the fire sign-off. The latest
record per kind decides, so a fail after a pass blocks and a pass
after a fail clears. `readiness` shows, per element, exactly what
still blocks fit-up.

## Money and storage

Costs (materials, labour, hire, transport) are recorded against
each element's estimate; the production report rolls up estimated
versus actual with the variance, spend by kind, overdue tasks,
unsigned elements and planned moves. Striking and storing are moves
too, with crew sizes and locations, so `storage` can say where every
flat actually is. A stored element can return to `in_build` for a
revival or be disposed of.
