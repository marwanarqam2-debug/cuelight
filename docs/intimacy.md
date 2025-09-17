# Intimacy coordination

The `intimacy` command group is the intimacy coordinator's desk:
which moments of staged intimacy a production contains, who takes
part, what each participant has consented to and where their
boundaries sit, how each moment is choreographed, and the paper
trail — riders, closed rehearsals, check-ins and incidents — that
keeps the work safe and revocable. Consent is never assumed and
never permanent: it is recorded per participant, expires, and can
be withdrawn at any time, and approval cannot stand on consent that
no longer exists.

## Scenes and participants

`intimacy scene-add CODE PRODUCTION TITLE KIND [--act-scene TEXT]
[--coordinator PERSON] [--nudity none|partial|full]
[--open-rehearsal]` drafts a scene. Kinds are `kiss`, `embrace`,
`simulated_sex`, `nudity`, `intimate_violence` and `other`.
Rehearsals are closed by default. Scenes walk
`draft -> assessed -> choreographed -> approved` with no skipping,
and `scene-retire CODE` retires a scene from any of those states.
`scene-coordinator CODE PERSON` assigns or replaces the coordinator;
the coordinator is an active person and may never be a participant
of the same scene, in either direction.

`intimacy participant-add SCENE PERSON [--role TEXT]
[--valid-days N] [--boundaries TEXT] [--understudy PERSON]` names a
participant, consent still pending. Participants are active people,
named once per scene; an understudy is neither the participant nor
the coordinator. Assessment (`scene-assess CODE`) needs a
coordinator and at least one participant. An approved scene is
frozen for participant, step and coordinator edits until it is
retired or drops back; check-ins and incidents still land on it.

## Consent and boundaries

`intimacy consent-record SCENE PERSON DATE [--valid-days N]` records
consent (180 days by default, valid through the expiry date);
`consent-decline SCENE PERSON` declines pending consent and
`consent-withdraw SCENE PERSON` withdraws given consent. Withdrawal
— direct or via a `withdrawn` check-in — drops an approved scene
back to `choreographed` and clears the approver. Expired consent
counts as no consent everywhere, and can be renewed by recording
consent again.

`intimacy boundary-declare CODE PERSON PRODUCTION CATEGORY LEVEL
DATE` declares a boundary. Categories are `kissing`, `touch_torso`,
`touch_legs`, `touch_face`, `nudity`, `simulated_sex`, `language`
and `other`; levels are `allowed`, `ask_first` and `not_allowed`.
The latest declaration per person, production and category governs
(`boundaries --current` shows only governing declarations). A
choreography step whose contact category is `not_allowed` for any
participant is refused outright; `ask_first` steps are allowed but
flagged as readiness warnings, and a boundary tightened after steps
exist blocks approval until the choreography changes.

## Choreography and approval

`intimacy step-add SCENE SEQUENCE DESCRIPTION CATEGORY SECONDS
[--checkpoint]` adds one choreography step. Sequences are unique
per scene; gaps may be stored while drafting, but
`scene-choreograph CODE` and approval require the sequence
contiguous from 1. Scenes of kind `simulated_sex` or with any
nudity need at least one consent-checkpoint step to approve.

`intimacy readiness SCENE [--as-of DATE]` is the exact approval
gate: coordinator assigned, every participant currently consented,
steps contiguous, checkpoint present where required, no step
crossing a `not_allowed` boundary, a signed rider for every
participant when there is nudity, no open or under-review incident,
and no participant whose latest check-in is a concern. It exits 1
while blockers remain. `scene-approve CODE [--as-of DATE]` runs the
same gate and refuses, listing the blockers.

## Riders

`intimacy rider-add CODE PRODUCTION PERSON VERSION TERMS` drafts one
version of a person's intimacy rider; a version is recorded once per
production and person. `rider-sign CODE DATE` signs a draft and
supersedes any previously signed rider for that production and
person. A signed rider is required for every participant before a
scene with nudity can be approved; a draft does not count.

## Rehearsals

`intimacy rehearsal-add CODE SCENE STARTS_AT ENDS_AT ROOM [--open |
--closed]` books a rehearsal for an assessed, choreographed or
approved scene, closed unless the scene or the flag says otherwise.
Room and coordinator are each refused double-booking against live
rehearsals; back-to-back bookings are fine, and cancelling frees
both. `rehearsal-attendee-add REHEARSAL PERSON [--essential]` adds
an attendee: in a closed rehearsal only participants, understudies,
the coordinator and people explicitly marked essential may attend.
`rehearsal-complete CODE` and `rehearsal-cancel CODE REASON` close
a scheduled rehearsal; attendees cannot join a completed or
cancelled one.

## Garments and laundry

`intimacy garment-add CODE NAME KIND QUANTITY [--size TEXT]
[--unit-cost AMOUNT]` registers a stock line of modesty garments,
barriers or robes. `garment-loan CODE GARMENT PERSON QUANTITY
LOANED_AT [--scene SCENE]` loans from available stock — quantity
less what is out or in the laundry — and over-loans are refused.
With a scene named, the borrower must be a participant of that
scene whose consent is current on the loan date.
`garment-return CODE RETURNED_AT` sends a loan to the laundry,
where it stays unavailable until `garment-laundry CODE` marks it
clean. `garment-lost CODE` marks an out or in-laundry loan lost and
permanently reduces the stock. `garment-retire CODE` retires a line
with nothing out or in the laundry. Money is integer cents;
`garments` and `garment-loans` show stock and loan values.

## Check-ins and incidents

`intimacy checkin-add CODE SCENE PERSON KIND STATUS CHECKED_AT
[--performance ID]` records a participant check-in (`pre_show`,
`post_show` or `rehearsal`; `ok`, `concern` or `withdrawn`). A
`concern` blocks readiness until a later `ok` for the same person
and scene; a `withdrawn` check-in withdraws consent with the
approval cascade above.

`intimacy incident-add CODE SCENE REPORTED_BY SEVERITY DESCRIPTION
[--reporter-person PERSON]` opens an incident. Open and
under-review incidents block approval. `incident-review CODE` moves
an incident under review; `incident-resolve CODE RESOLUTION`
resolves it, and the reporter cannot resolve their own incident. A
`critical` incident drops an approved scene back to
`choreographed`.

## Reports

- `intimacy readiness SCENE [--as-of DATE]` — the approval gate:
  blockers, warnings, participant consent states, steps and total
  seconds, open incidents and rider status. Exits 1 while blockers
  remain.
- `intimacy consent-report AS_OF [--within-days N]` — consents
  expiring inside the window, already expired, declined, withdrawn
  and still pending (retired scenes excluded). Exits 1 while
  expired, declined or withdrawn consents exist.
- `intimacy digest AS_OF` — scenes by status, scenes not ready with
  blocker counts, open incidents by severity, garments out, in
  laundry and lost with values, rehearsals in the next 30 days, and
  expiring consents. Exits 1 while scenes are not ready or critical
  incidents are open.
