# Choreo: fight, intimacy and stunt safety

A choreographed sequence is a moment that can hurt someone: a
fight, an intimacy beat, a stunt. This module keeps the safety
conditions around it explicit and enforceable.

## Coordinators

High-risk work needs a coordinator certified for that kind of
sequence, certification current on the performance date. The
coordinator may never participate in their own sequence.

```bash
cuelight choreo certify CARA fight 2022-01-01 2027-01-01 --body "Fight Guild"
cuelight choreo coordinators --kind fight --as-of 2022-10-01
```

## Sequences, participants, consent

```bash
cuelight choreo add HAMLET DUEL "Act 5 duel" --kind fight --risk high --coordinator CARA
cuelight choreo participant HAMLET DUEL ALICE
cuelight choreo participant HAMLET DUEL BEN
cuelight choreo consent HAMLET DUEL ALICE --granted-at 2022-09-01T10:00
cuelight choreo status HAMLET DUEL active --as-of 2022-09-15
```

Participants must hold a signed contract on the production. Fights
and intimacy beats need at least two participants, stunts one.
Every participant must consent before activation; intimacy consent
needs a named witness. Consent can be withdrawn at any time —
withdrawing suspends an active sequence immediately, and a
sequence with non-current consent cannot even be called to a
check. Re-consent plus reactivation restores it.

## Check calls

```bash
cuelight choreo check HAMLET DUEL --scheduled-for 2022-10-01T18:00 --performance-id 1
cuelight choreo check-record 1 passed --checked-by CARA --checked-at 2022-10-01T18:05
```

A check call rehearses the sequence before curtain (scheduling one
after curtain is refused). A participant cannot check their own
sequence. A failed check suspends the sequence.

## Incidents

```bash
cuelight choreo incident HAMLET DUEL "Contact to the head" \
    --occurred-at 2022-10-01T18:25 --severity major --performance-id 1
cuelight choreo incident-close 1 "Re-choreographed at distance"
```

A major incident suspends an active sequence; an open major
incident blocks clearance until closed with a resolution.

## Clearance

```bash
cuelight choreo clearance 1
cuelight choreo report HAMLET
```

For one performance, clearance lists every sequence and exactly
why it may or may not go on: sequence active, consent current for
every participant, high-risk coordinator certified on the date,
latest check inside the sequence's check window (default 7 days)
before curtain passed, and no open major incident.
