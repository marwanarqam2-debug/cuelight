# Surtitles and captions

Translated dialogue above the proscenium and same-language captions
are access provision, and they fail in predictable ways: the wrong
revision runs, the text is too fast to read, the board cannot fit the
lines, or nobody is booked to operate. The `surtitle` group keeps the
whole chain — script, revision, cues, translator, board, operator,
show run — in one auditable place.

## Scripts and revisions

A **script** is one production in one language, `surtitle` or
`caption`; a production has at most one of each language/kind pair.
Work happens in numbered **revisions**: `draft -> in_review ->
approved -> locked`. A revision with no cues cannot go to review,
approval names a reviewer, and locking supersedes the previously
locked revision, so exactly one revision per script is show-ready.
Locked and superseded revisions are immutable — start a new draft
(`--copy-from` carries the cues over) instead of editing history.
Archiving a script is refused while performances still need it.

```bash
cuelight surtitle script-add HAMLET FR fr --title "Hamlet, français"
cuelight surtitle revision-add HAMLET FR
cuelight surtitle revision-status HAMLET FR 1 in_review --on 2022-08-01
cuelight surtitle revision-status HAMLET FR 1 approved --on 2022-08-03 --reviewer REV1
cuelight surtitle revision-status HAMLET FR 1 locked --on 2022-08-04
```

## Cue lines and reading speed

Each **cue** has a sequence number, an offset and duration in seconds,
an optional act/scene reference (validated against the production's
script breakdown), a speaker label and the text (at most 240
characters). Offsets must not run backwards as sequence advances —
the operator advances in order. Reading speed is computed per cue;
anything over 20 characters per second is flagged `FAST` in listings
and counted in revision statistics, because audiences simply cannot
read it in time.

```bash
cuelight surtitle cue-add HAMLET FR 1 1 "Qui est là ?" --offset 12 --duration 3 --act 1 --scene 1 --speaker BERNARDO
cuelight surtitle cues HAMLET FR 1 --over-speed
```

## Translation assignments

Translation is commissioned per revision: a named translator, a fee
in money (stored as integer USD cents) and a deadline. One live
assignment per revision; delivery records the date and whether it was
late; acceptance is separation of duties — the translator cannot
accept their own delivery, and likewise cannot approve the revision.
Cancelling frees the revision to be re-let.

```bash
cuelight surtitle translate-assign HAMLET FR 1 TRANS1 450.00 2022-07-20
cuelight surtitle translate-deliver 1 2022-07-22     # late, and says so
cuelight surtitle translate-accept 1 REV1
cuelight surtitle fees --production HAMLET
```

## Boards

**Boards** are the display hardware at a venue — LED board, projector,
tablets — each with lines × characters-per-line capacity, optionally
fixed to one stage. `board-check` wraps every cue at the board's line
width and lists the ones that overflow (too many lines, or a single
word wider than the board). A board in maintenance or retired cannot
be assigned, and cannot leave active service while performances are
booked on it.

```bash
cuelight surtitle board-add GRAND LED1 "Proscenium LED" --lines 2 --chars 42 --stage MAIN
cuelight surtitle board-check GRAND LED1 HAMLET FR 1
```

## Performance assignments and runs

An **assignment** binds a locked revision, a board and a named
operator to one performance. It refuses: a revision that is not
locked, a script from another production, a board at the wrong venue
or fixed to another stage, cues that overflow the board, a second
live assignment in the same language and kind for that performance,
and a board or operator already committed to an overlapping
performance (overlap uses the production runtime).

The show itself is a **run**: start it, advance the cue count as the
operator works (never backwards, never past the final cue), log
incidents (`missed_cue`, `freeze`, `wrong_language`, `board_failure`,
`late_start`) with severity, and finish. Completing short of the last
cue, or abandoning, needs a note. A completed run completes its
assignment.

```bash
cuelight surtitle assign 42 HAMLET FR 1 GRAND LED1 OP1
cuelight surtitle run-start 1 2022-08-14T19:30
cuelight surtitle run-advance 1 120
cuelight surtitle run-incident 1 freeze "Board froze for 20 seconds" --severity major --at-offset 1800
cuelight surtitle run-finish 1 2022-08-14T22:05
```

## Reports

- `surtitle readiness --as-of ... --days 14` — upcoming performances
  whose productions have active scripts, and exactly what each is
  missing (locked revision, assignment, operator, board). Exits 1
  while anything is not ready.
- `surtitle coverage HAMLET` — per script: locked revision, cue
  count, over-speed cues, average/max reading speed, and how far the
  last cue reaches into the advertised runtime.
- `surtitle fees` — translation spend by status and translator,
  outstanding fees and late deliveries.
- `surtitle incidents` — incident totals by kind and severity, and
  how many are still unresolved.
